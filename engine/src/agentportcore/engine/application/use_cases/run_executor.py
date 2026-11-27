from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from agentportcore.engine.application.deps import (
    dag_state_repository,
    event_bus,
    lease_manager,
    logger,
    metrics,
    run_repository,
    security_gateway,
    step_tracer,
)
from agentportcore.engine.application.use_cases.agent_stream import (
    build_langchain_messages,
    run_dag_node,
    stream_agent_with_cancel,
)
from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan
from agentportcore.engine.application.use_cases.dag_plan import (
    build_plan_from_query,
    build_plan_tiered,
)
from agentportcore.engine.application.use_cases.memory_service import (
    memory_orchestrator,
)
from agentportcore.engine.application.use_cases.run_support import (
    _compute_manifest,
    _load_run,
    _persist_manifest,
    persist_assistant_message,
)
from agentportcore.engine.domain.value_objects.step import StepType
from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

if TYPE_CHECKING:
    from agentportcore.engine.domain.value_objects.run_context import RunContext


async def execute_run(run_id: str) -> None:
    run = await _load_run(run_id)
    if run is None:
        logger.warning(f"run {run_id} not found")
        return
    if run.status != "running":
        logger.debug(f"run {run_id} not in running state: {run.status}")
        return
    if run.owner_worker_id and run.owner_worker_id != lease_manager.worker_id:
        logger.warning(f"run {run_id} owned by {run.owner_worker_id}, not ours ({lease_manager.worker_id})")
        return

    from agentportcore.engine.infrastructure.observability.otel_tracer import (
        RunTraceContext,
        _current_run_id,
        enter_langfuse_run_trace,
        reset_langfuse_run_trace,
    )

    async with RunTraceContext(
        run_id=run_id,
        agent_slug=run.agent_slug,
        attributes={"run_type": str(run.run_type)},
    ):
        _run_id_token = _current_run_id.set(run_id)
        _langfuse_token = enter_langfuse_run_trace(run_id)
        try:
            ctx = lease_manager.create_run_context(run_id)
            _run_start = time.time()
            metrics.start_run(run_id)

            await ctx.start()

            await _setup_tenant_isolation(run_id=run_id, uid=run.uid)

            gate_span = tracer.start_span(
                "security_gate",
                attributes={"uid": run.uid, "project_id": str(run.project_id)},
            )
            try:
                security_result = await security_gateway.verify_four_layer_gate(
                    uid=run.uid,
                    project_id=run.project_id,
                    thread_id=str(run.conversation_thread_id) if run.conversation_thread_id else None,
                    run_id=str(run.id),
                )
                gate_span.set_attribute("gate_passed", security_result.passed)
                gate_span.set_attribute("gate_level", security_result.level)
            finally:
                gate_span.end()
                tracer.end_span(gate_span)

            if not security_result.passed:
                logger.error(f"security gate failed for run {run_id}: {security_result.details}")
                metrics.incr("agentportcore_run_security_violation", labels={"level": security_result.level})
                metrics.observe("agentportcore_run_duration_seconds", time.time() - _run_start)
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "security_blocked"})
                await lease_manager.mark_run_terminal(
                    run_id,
                    "failed",
                    error_type="SecurityViolation",
                    error_message=f"Security check failed at level {security_result.level}",
                )
                await event_bus.publish(run_id, "run_failed", {"error": "Security violation"})
                return

            checkpoint_thread_id = run.checkpoint_thread_id or (
                str(run.conversation_thread_id) if run.conversation_thread_id else None
            )
            current = await run_repository.get(run_id)
            if current and current.checkpoint_thread_id is None and checkpoint_thread_id:
                await run_repository.update_checkpoint_thread_id(run_id, checkpoint_thread_id)

            await event_bus.publish(run_id, "run_started", {"run_type": str(run.run_type)})

            agent_start_step = await step_tracer.create_step(
                run_id,
                StepType.AGENT_START,
                agent_id=run.agent_slug,
                input_data={"run_type": str(run.run_type), "plan_type": run.plan_type},
            )

            input_data = run.input_payload or {}
            agent_context = input_data.get("agent_context", {}) if isinstance(input_data, dict) else {}

            try:
                from dataclasses import asdict

                from agentportcore.engine.agents.memory.checkpoint_service import working_memory_checkpoint
                from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

                current_query = str(agent_context.get("query", "") or input_data.get("message", ""))
                wm = await cognitive_orchestrator.build_context(
                    agent_slug=run.agent_slug,
                    current_query=current_query,
                    conversation_thread_id=str(run.conversation_thread_id) if run.conversation_thread_id else None,
                    plan=run.plan_data,
                    uid=run.uid,
                )
                if wm.merged_context:
                    agent_context["working_memory"] = wm.merged_context
                    agent_context["wm_actual_tokens"] = wm.actual_tokens
                    if isinstance(input_data, dict):
                        input_data["agent_context"] = agent_context
                        run.input_payload = input_data

                try:
                    await working_memory_checkpoint.save_checkpoint(
                        run_id=run_id,
                        conversation_thread_id=str(run.conversation_thread_id) if run.conversation_thread_id else "",
                        snapshot=asdict(wm),
                    )
                except Exception as cp_exc:
                    logger.debug(f"run {run_id} working memory checkpoint save failed: {cp_exc}")
            except Exception as wm_exc:
                logger.debug(f"run {run_id} working memory build failed: {wm_exc}")

            messages = await build_langchain_messages(run)
            await event_bus.publish(
                run_id,
                "run_input",
                {"message_count": len(messages), "preview": messages[-1].content[:200] if messages else ""},
            )

            manifest, fingerprint = await _compute_manifest(run.agent_slug, agent_context)
            await _persist_manifest(run_id, manifest, fingerprint)

            plan_type = run.plan_type or agent_context.get("plan_type")
            final_output = ""
            dag_run_result: dict[str, Any] | None = None

            if plan_type and plan_type == "group_chat":
                final_output = await _execute_group_chat_plan(
                    run=run,
                    run_id=run_id,
                    plan_type=plan_type,
                    agent_context=agent_context,
                    ctx=ctx,
                )
            elif plan_type and plan_type in ("plan_execute", "full_orchestration", "sequential"):
                _pd = run.plan_data or {}
                if _pd.get("complexity_source") is not None:
                    agent_context.setdefault("complexity_source", _pd["complexity_source"])
                if _pd.get("complexity_confidence") is not None:
                    agent_context.setdefault("complexity_confidence", _pd["complexity_confidence"])
                final_output, dag_run_result = await _execute_dag_plan(
                    run=run,
                    run_id=run_id,
                    plan_type=plan_type,
                    agent_context=agent_context,
                    ctx=ctx,
                )
            elif plan_type and plan_type == "handoff":
                logger.warning(
                    f"[run_executor] plan_type=handoff (old SwarmRouter v1) → redirecting to SwarmV20Agent "
                    f"(DEPRECATED since 2026-11-03)"
                )
                run.agent_slug = "SwarmV20Agent"
                agent_context["plan_type"] = None
                async for event in stream_agent_with_cancel(run, messages, ctx, agent_context):
                    if event is None:
                        continue
                    event_type, payload, thread_id, output_snippet = event
                    if output_snippet:
                        final_output = output_snippet
                    await event_bus.publish(run_id, event_type, payload, thread_id=thread_id)
                    if ctx.is_cancelled():
                        break
            else:
                use_swarm = bool(agent_context.get("use_swarm", False))
                if use_swarm and run.agent_slug != "SwarmV20Agent":
                    logger.warning(
                        f"[run_executor] use_swarm=True on {run.agent_slug} → redirecting to SwarmV20Agent "
                        f"(old SwarmRouter v1 is DEPRECATED since 2026-11-03)"
                    )
                    run.agent_slug = "SwarmV20Agent"
                    agent_context["use_swarm"] = False
                async for event in stream_agent_with_cancel(run, messages, ctx, agent_context):
                        if event is None:
                            continue
                        event_type, payload, thread_id, output_snippet = event
                        if output_snippet:
                            final_output = output_snippet
                        await event_bus.publish(run_id, event_type, payload, thread_id=thread_id)
                        if ctx.is_cancelled():
                            break

            if ctx.lease_lost:
                logger.warning(f"run {run_id} lease lost during execution, will mark terminal")
                metrics.observe("agentportcore_run_duration_seconds", time.time() - _run_start)
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "lease_lost"})

            _duration = time.time() - _run_start
            metrics.observe("agentportcore_run_duration_seconds", _duration)

            has_output = bool(final_output and final_output.strip())
            sla_degraded = bool(isinstance(dag_run_result, dict) and dag_run_result.get("degraded"))
            is_user_cancel = ctx.is_cancelled() and not ctx.lease_lost and not sla_degraded

            if is_user_cancel:
                await lease_manager.mark_run_terminal(run_id, "cancelled")
                await event_bus.publish(run_id, "run_cancelled", {})
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "cancelled"})
            elif ctx.lease_lost and not has_output:
                await lease_manager.mark_run_terminal(run_id, "cancelled")
                await event_bus.publish(run_id, "run_cancelled", {})
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "cancelled"})
            else:
                if ctx.lease_lost and has_output:
                    logger.info(
                        f"run {run_id} lease lost but output generated ({len(final_output)} chars), "
                        "marking as completed"
                    )
                await lease_manager.mark_run_terminal(
                    run_id,
                    "completed",
                    output_preview=final_output[:500],
                )
                await event_bus.publish(
                    run_id,
                    "run_completed",
                    {"output_preview": final_output[:500], "degraded": sla_degraded},
                )
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "completed"})
                if sla_degraded:
                    metrics.incr("agentportcore_sla_degrade_triggered", labels={"agent": run.agent_slug})
                conv_thread = str(run.conversation_thread_id) if run.conversation_thread_id else ""
                if conv_thread and final_output:
                    await persist_assistant_message(conv_thread, run.uid, final_output)
                try:
                    completed_step = await step_tracer.create_step(
                        run_id,
                        StepType.RUN_COMPLETED,
                        agent_id=run.agent_slug,
                        input_data={"output_preview": final_output[:500]},
                    )
                    await step_tracer.complete_step(completed_step, output_data={"preview": final_output[:1000]})
                    await step_tracer.complete_step(agent_start_step, status="completed")
                except Exception as cleanup_exc:
                    logger.error(f"run {run_id} post-completion step tracer error: {cleanup_exc}")
                try:
                    if memory_orchestrator.is_enabled:
                        from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

                        run_result = {
                            "conversation": [
                                {"role": "user", "content": str((run.input_payload or {}).get("message", ""))},
                                {"role": "assistant", "content": final_output},
                            ],
                            "agent_slug": run.agent_slug,
                            "run_output": final_output,
                        }
                        await cognitive_orchestrator.consolidate_after_run(
                            run_id=run_id,
                            run_result=run_result,
                            success=True,
                            dag_run_result=dag_run_result,
                            uid=run.uid,
                        )
                except Exception as mem_exc:
                    logger.error(f"run {run_id} memory consolidation error: {mem_exc}")
        except Exception as exc:
            logger.error("run {} execution error: {}", run_id, repr(exc), exc_info=True)
            metrics.observe("agentportcore_run_duration_seconds", time.time() - _run_start)
            metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "failed"})
            await lease_manager.mark_run_terminal(
                run_id,
                "failed",
                error_type=type(exc).__name__,
                error_message=str(exc)[:2000],
            )
            failed_step = await step_tracer.create_step(
                run_id,
                StepType.RUN_FAILED,
                agent_id=run.agent_slug,
                input_data={"error_type": type(exc).__name__, "error_message": str(exc)[:500]},
            )
            await step_tracer.complete_step(failed_step, status="failed", error_message=str(exc)[:2000])
            await event_bus.publish(run_id, "run_failed", {"error": str(exc)[:500]})

            try:
                if memory_orchestrator.is_enabled:
                    from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

                    failed_dag_run_result = getattr(exc, "dag_run_result", None)
                    run_result = {
                        "conversation": [
                            {"role": "user", "content": str((run.input_payload or {}).get("message", ""))},
                            {"role": "assistant", "content": f"[error] {type(exc).__name__}: {str(exc)[:2000]}"},
                        ],
                        "agent_slug": run.agent_slug,
                        "run_output": "",
                    }
                    await cognitive_orchestrator.consolidate_after_run(
                        run_id=run_id,
                        run_result=run_result,
                        success=False,
                        dag_run_result=failed_dag_run_result,
                        uid=run.uid,
                    )
            except Exception as mem_exc:
                logger.debug(f"run {run_id} failed-memory consolidation error: {mem_exc}")
        finally:
            await ctx.close()
            _current_run_id.reset(_run_id_token)
            reset_langfuse_run_trace(_langfuse_token)


async def _setup_tenant_isolation(*, run_id: str, uid: str) -> None:
    try:
        await security_gateway.set_rls_user(uid)
    except Exception as exc:
        logger.error(
            f"RLS user setup FAILED for run={run_id}, uid={uid}: {exc}. Tenant isolation may be compromised!",
            exc_info=True,
        )
        await event_bus.publish(
            run_id,
            "security_warning",
            {
                "type": "rls_setup_failed",
                "uid": uid,
                "run_id": run_id,
                "error": str(exc)[:500],
            },
        )


async def _execute_swarm_run(
    *,
    run,
    run_id: str,
    messages: list,
    ctx,
    agent_context: dict,
) -> str:
    raise NotImplementedError(
        "[DEPRECATED 2026-11-03] Old SwarmRouter v1 is permanently removed. "
        "All swarm execution goes through SwarmV20Agent → build_swarm_graph() → LangGraph Send + Command.PARENT."
    )

async def _stream_summarize_results(
    *,
    run_id: str,
    user_query: str,
    node_results: dict[str, Any],
    ctx: Any,
    max_sources_for_prompt: int = 6,
    repair_hints: list[str] | None = None,
    current_answer: str | None = None,
) -> str:
    """用 LLM 流式汇总多节点结果.

    通过 event_bus 推送 loading (chunk) 和 assistant_message (final) 事件.
    前端收到 assistant_message 后做全量替换, 实现打字效果.
    如果只有一个有效结果, 跳过汇总直接透传 (repair_hints 模式除外, 需走 LLM 针对性修复).
    """
    from agentportcore.engine.domain.entities.task_result import (
        TaskStatus,
        task_result_to_text,
        task_status_of,
    )

    valid_items = [
        (nid, task_result_to_text(out)) for nid, out in node_results.items()
        if out and task_status_of(out) == TaskStatus.SUCCESS
    ]
    if not valid_items:
        all_out = "\n\n".join(
            task_result_to_text(v) for v in node_results.values()
        ) if node_results else ""
        await event_bus.publish(run_id, "assistant_message", {"content": all_out, "role": "assistant"})
        return all_out

    if len(valid_items) == 1 and not repair_hints:
        only_id, only_out = valid_items[0]
        await event_bus.publish(run_id, "assistant_message", {"content": only_out, "role": "assistant"})
        return only_out

    sources_text_parts: list[str] = []
    for nid, out in valid_items[:max_sources_for_prompt]:
        snippet = out[:2500]
        sources_text_parts.append(f"--- 来源 {nid} ---\n{snippet}")
    sources_text = "\n\n".join(sources_text_parts)

    if repair_hints:
        hints_text = "\n".join(f"- {h}" for h in repair_hints)
        system_prompt = (
            "你是一个回答修复器. 质量门禁检测到当前最终回答存在问题, 你需要基于原始工具结果 "
            "针对性地修复, 产出一份通过门禁的高质量最终回答. 规则:\n"
            "1. 严格依据下方原始工具结果修正, 禁止编造工具结果中不存在的数字或事实.\n"
            "2. 逐条修复列出的问题 (相关性/格式/安全性/幻觉/token 预算等).\n"
            "3. 不要提及 \"质量门禁\" 或 \"修复\" 等内部实现细节.\n"
            "4. 直接输出给用户的最终回答, 不要写引导语.\n"
            "5. 保持原回答中正确的数据、列表、表格等结构信息.\n"
        )
        user_prompt = (
            f"用户原始问题: {user_query}\n\n"
            f"原始工具结果:\n{sources_text}\n\n"
            f"当前回答:\n{current_answer or ''}\n\n"
            f"质量门禁检测到的问题:\n{hints_text}\n\n"
            f"请基于原始工具结果修复上述问题, 输出一份合格的最终回答."
        )
    else:
        system_prompt = (
            "你是一个多智能体结果汇总器. 你的任务是把多个子智能体对同一用户问题的独立回答, "
            "整合成一份高质量、去重、结构清晰的最终回答. 规则:\n"
            "1. 抓住重点, 合并重复内容, 消除矛盾.\n"
            "2. 如果多个来源存在共识, 合并为一条; 如果存在分歧, 标注不同观点.\n"
            "3. 不要提及 \"来源 X\" 或 \"子智能体 Y\" 等内部实现细节.\n"
            "4. 直接输出给用户的最终回答, 开头不要写 \"根据多来源分析\" 之类的引导语.\n"
            "5. 保持原回答中的具体数据、列表、表格等结构信息.\n"
        )
        user_prompt = f"用户原始问题: {user_query}\n\n以下是多个子智能体的独立回答:\n\n{sources_text}\n\n请整合为一份最终回答."

    try:
        from agentportcore.engine.planning.llm_gateway import llm_gateway

        llm = llm_gateway.get_chat_model(temperature=0.3)
        from langchain_core.messages import HumanMessage, SystemMessage
        messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
    except Exception as exc:
        logger.error(f"[summarize] llm init failed: {exc}")
        fallback = "\n\n".join(f"## {nid}\n{out}" for nid, out in valid_items)
        await event_bus.publish(run_id, "assistant_message", {"content": fallback, "role": "assistant"})
        return fallback

    full_content = ""
    _batch = ""
    _flush_interval = 0.05
    import time as _time
    _last_flush = _time.monotonic()

    async def _flush():
        nonlocal _batch, _last_flush
        if _batch:
            await event_bus.publish(run_id, "loading", {"content": _batch})
            _batch = ""
        _last_flush = _time.monotonic()

    try:
        async for chunk in llm.astream(messages):
            if ctx.is_cancelled():
                break
            text = getattr(chunk, "content", None) or ""
            if isinstance(text, list):
                text = "".join(b.get("text", "") for b in text if isinstance(b, dict))
            if text:
                full_content += text
                _batch += text
                if (_time.monotonic() - _last_flush) >= _flush_interval:
                    await _flush()
    except Exception as exc:
        logger.error(f"[summarize] stream failed: {exc}")
        if not full_content:
            fallback = "\n\n".join(f"## {nid}\n{out}" for nid, out in valid_items)
            await event_bus.publish(run_id, "assistant_message", {"content": fallback, "role": "assistant"})
            return fallback

    await _flush()

    if ctx.is_cancelled():
        return full_content

    await event_bus.publish(run_id, "assistant_message", {"content": full_content, "role": "assistant"})
    return full_content


async def _produce_degraded_output(
    *,
    run,
    run_id: str,
    user_query: str,
    dag_results: dict[str, Any] | None,
    primary_agent: str,
    agent_context: dict,
) -> str:
    """SLA degrade 兜底产出: 复用已完成节点部分结果, 否则切 L1 简化模板单节点快速执行.

    任何异常都吞掉并返回降级提示文本, 确保用户拿到非空结果而非空失败.
    """
    try:
        from agentportcore.engine.domain.entities.task_result import (
            TaskStatus,
            task_result_to_text,
            task_status_of,
        )

        parts: list[str] = []
        for nid, out in (dag_results or {}).items():
            if out and task_status_of(out) == TaskStatus.SUCCESS:
                text = task_result_to_text(out)
                if text and text.strip():
                    parts.append(text)
        if parts:
            merged = "\n\n".join(parts)
            try:
                await event_bus.publish(run_id, "assistant_message", {"content": merged, "role": "assistant"})
            except Exception:
                pass
            return merged
    except Exception as exc:
        logger.debug(f"[degrade] partial results merge failed: {exc}")

    try:
        from agentportcore.engine.application.use_cases.agent_stream import run_dag_node
        from agentportcore.engine.application.use_cases.dag_plan import build_plan_from_query
        from agentportcore.engine.domain.entities.task_result import task_result_to_text

        l1_plan = build_plan_from_query(
            complexity_level="L1",
            plan_type="plan_execute",
            primary_agent=primary_agent,
        )
        if l1_plan.nodes:
            l1_node = l1_plan.nodes[0]
            thread_id = (
                f"{run.conversation_thread_id}:degrade:l1"
                if run.conversation_thread_id
                else f"{run_id}:degrade:l1"
            )
            result = await run_dag_node(
                run_id=run_id,
                node=l1_node,
                agent_context={**agent_context, "complexity_level": "L1", "user_query": user_query},
                inputs={},
                thread_id=thread_id,
                uid=str(getattr(run, "uid", "system")),
            )
            text = task_result_to_text(result)
            if text and text.strip():
                try:
                    await event_bus.publish(run_id, "assistant_message", {"content": text, "role": "assistant"})
                except Exception:
                    pass
                return text
    except Exception as exc:
        logger.debug(f"[degrade] L1 fallback execution failed: {exc}")

    fallback = f"[降级输出] 由于 SLA 超时, 本次仅产出部分结果. 原始问题: {user_query[:200]}"
    try:
        await event_bus.publish(run_id, "assistant_message", {"content": fallback, "role": "assistant"})
    except Exception:
        pass
    return fallback


async def _execute_group_chat_plan(
    *,
    run,
    run_id: str,
    plan_type: str,
    agent_context: dict,
    ctx,
) -> str:
    """Group Chat 执行路径.

    从 agent_context 读取 group_chat_participants / group_chat_rounds,
    构造 DagPlan(plan_type="group_chat"), 交给 GroupChatExecutor 执行.
    """
    from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import GroupChatExecutor
    from agentportcore.engine.domain.entities.dag import DagPlan

    participants: list[str] = agent_context.get("group_chat_participants", [])
    rounds: int = int(agent_context.get("group_chat_rounds", 3))
    orchestrator: str = agent_context.get("group_chat_orchestrator", "rule")

    if not participants:
        logger.warning(
            f"group_chat run {run_id}: no participants in agent_context, fallback to direct run"
        )
        return agent_context.get("fallback_output", "")

    dag_plan = DagPlan(
        plan_type="group_chat",
        group_chat_participants=participants,
        group_chat_rounds=rounds,
        group_chat_orchestrator=orchestrator,
    )

    async def _gc_run_handler(node: Any, inputs: dict) -> "TaskResult":
        from agentportcore.engine.agents.registry import agent_registry
        from agentportcore.engine.domain.entities.task_result import TaskResult, task_error, task_ok
        from langchain_core.messages import AIMessage, HumanMessage

        chat_history: list[dict] = inputs.get("chat_history", [])
        messages: list = []
        for msg in chat_history:
            role = msg.get("speaker", "")
            content = msg.get("content", "")
            if role == participants[0]:
                messages.append(HumanMessage(content=f"[{role}]: {content}"))
            else:
                messages.append(AIMessage(content=f"[{role}]: {content}"))

        target_agent = await agent_registry.get(node.agent_slug)
        if target_agent is None:
            return task_error(error=f"agent not registered: {node.agent_slug}")

        try:
            graph = await target_agent.get_graph(context=agent_context)
        except Exception as exc:
            return task_error(error=f"graph build failed for {node.agent_slug}: {exc}")

        user_msg = HumanMessage(
            content=f"[GroupChat Round] 作为 {node.agent_slug}, 你需要基于上面的讨论继续发言。"
        )
        config = {
            "configurable": {
                "thread_id": f"{run.conversation_thread_id}:gc:{node.node_id}",
                "uid": run.uid,
                "run_id": run_id,
            },
            "recursion_limit": 25,
        }

        full_content = ""
        try:
            result = await graph.ainvoke([*messages, user_msg], config)
            if isinstance(result, dict):
                full_content = result.get("output", "") or result.get("messages", [{}])[-1].get("content", "")
            elif hasattr(result, "content"):
                full_content = result.content
            else:
                full_content = str(result)
        except Exception as exc:
            return task_error(error=f"agent invocation failed: {exc}")

        return task_ok(text=full_content)

    executor = GroupChatExecutor()
    gc_result = await executor.execute(
        run_id=run_id,
        plan=dag_plan,
        run_handler=_gc_run_handler,
        cancel_checker=lambda: ctx.is_cancelled(),
    )

    chat_history = gc_result.pop("_group_chat_history", [])
    gc_as_dict: dict[str, str] = {}
    for i, entry in enumerate(chat_history):
        speaker = entry.get("speaker", "unknown")
        round_num = entry.get("round", "?")
        content = str(entry.get("content", ""))
        gc_as_dict[f"{speaker}_r{round_num}_{i}"] = f"[{speaker}] Round {round_num}:\n{content}"

    user_query = agent_context.get("user_query", "") or (run.input_payload or {}).get("message", "")
    final_output = await _stream_summarize_results(
        run_id=run_id,
        user_query=user_query,
        node_results=gc_as_dict,
        ctx=ctx,
    )

    await event_bus.publish(
        run_id,
        "dag_plan_complete",
        {
            "plan_type": "group_chat",
            "success": True,
            "participants": participants,
            "rounds": rounds,
        },
    )

    return final_output


async def _execute_handoff_plan(
    *,
    run,
    run_id: str,
    messages: list,
    ctx: RunContext,
    agent_context: dict,
) -> str:
    raise NotImplementedError(
        "[DEPRECATED 2026-11-03] Old SwarmRouter v1 is permanently removed. "
        "All swarm execution goes through SwarmV20Agent → build_swarm_graph() → LangGraph Send + Command.PARENT."
    )

async def _execute_swarm_v20_fused(
    *,
    run,
    run_id: str,
    user_query: str,
    agent_context: dict,
    ctx,
    dag_span,
) -> tuple[str, dict[str, Any]]:
    """tier3 兜底执行: 委托 Swarm V20 动态编排, 仅承担融合外壳的 execute 阶段。

    security_gate/approval 由调用方在前置串接, quality_gate/closure 由调用方在
    后置共享执行; 本函数只负责把 execute 交给 SwarmV20Agent 并收集最终输出。
    """
    _original_agent_slug = run.agent_slug
    run.agent_slug = "SwarmV20Agent"
    agent_context = dict(agent_context)
    agent_context["plan_type"] = None
    agent_context["use_swarm"] = False
    agent_context.setdefault("user_query", user_query)

    final_output = ""
    try:
        messages = await build_langchain_messages(run)
        async for event in stream_agent_with_cancel(run, messages, ctx, agent_context):
            if event is None:
                continue
            event_type, payload, thread_id, output_snippet = event
            if output_snippet:
                final_output = output_snippet
            try:
                await event_bus.publish(run_id, event_type, payload, thread_id=thread_id)
            except Exception:
                pass
            if ctx.is_cancelled():
                break
    finally:
        run.agent_slug = _original_agent_slug
        try:
            dag_span.set_attribute("swarm_v20_fused", True)
        except Exception:
            pass

    if final_output and final_output.strip():
        try:
            await event_bus.publish(
                run_id, "assistant_message", {"content": final_output, "role": "assistant"}
            )
        except Exception:
            pass

    dag_results: dict[str, Any] = {"swarm_v20": {"final_output": final_output}}
    logger.info(
        f"[swarm_v20_fused] run={run_id} delegated to SwarmV20Agent, output_len={len(final_output)}"
    )
    return final_output, dag_results


async def _execute_dag_plan(
    *,
    run,
    run_id: str,
    plan_type: str,
    agent_context: dict,
    ctx: RunContext,
) -> tuple[str, dict[str, Any] | None]:
    plan_data = run.plan_data or {}
    complexity_level = plan_data.get("complexity_level", "L3")
    primary_agent = plan_data.get("primary_agent", run.agent_slug)
    sub_agents = plan_data.get("sub_agents")
    need_verify = plan_data.get("need_verify", plan_type == "full_orchestration")

    agent_context = dict(agent_context)
    agent_context.setdefault("user_query", plan_data.get("user_query", "") or (run.input_payload or {}).get("message", ""))
    agent_context.setdefault("complexity_level", complexity_level)
    agent_context.setdefault("primary_agent", primary_agent)

    dag_span = tracer.start_span(
        f"dag_plan.{plan_type}",
        attributes={
            "plan_type": plan_type,
            "complexity_level": complexity_level,
            "primary_agent": primary_agent,
            "verify_phase": need_verify,
        },
    )
    dag_plan = None
    dag_results: dict[str, Any] | None = None
    user_query = plan_data.get("user_query", "") or (run.input_payload or {}).get("message", "")
    try:
        # 规划前预处理: 模糊需求澄清 (ambiguous 自主补全) + 复杂度感知模型路由
        try:
            from agentportcore.engine.orchestrator.clarify import QueryClarityDetector
            from agentportcore.engine.planning.model_router import ModelRouter

            _clarity = await QueryClarityDetector().detect_async(user_query)
            metrics.incr(
                "agentportcore_clarification_triggered",
                labels={"level": _clarity.level},
            )
            agent_context["query_clarity"] = {
                "level": _clarity.level,
                "score": _clarity.score,
                "clarified_query": _clarity.clarified_query,
            }
            if _clarity.level == "ambiguous" and _clarity.clarified_query:
                user_query = _clarity.clarified_query
                plan_data["user_query"] = user_query
                agent_context["user_query"] = user_query
                logger.info(f"[clarify] query auto-completed (score={_clarity.score:.2f})")
            elif _clarity.level == "too_vague":
                logger.warning(
                    f"[clarify] query too vague (score={_clarity.score:.2f}), "
                    f"returning clarification questions"
                )
            try:
                await event_bus.publish(
                    run_id,
                    "query_clarity",
                    {
                        "level": _clarity.level,
                        "score": _clarity.score,
                        "suggested_questions": _clarity.suggested_questions,
                        "clarified_query": _clarity.clarified_query,
                        "clarification_required": _clarity.level == "too_vague",
                    },
                )
            except Exception:
                pass
            if _clarity.level == "too_vague":
                _clarification_questions = _clarity.suggested_questions or [
                    "请告诉我你具体需要什么帮助？"
                ]
                _clarification_text = (
                    "为了更准确地帮你，请先澄清以下问题：\n"
                    + "\n".join(f"- {q}" for q in _clarification_questions)
                )
                try:
                    await event_bus.publish(
                        run_id,
                        "assistant_message",
                        {"content": _clarification_text, "role": "assistant"},
                    )
                except Exception:
                    pass
                return _clarification_text, None

            _route_cfg = await ModelRouter().route(complexity_level)
            agent_context["model_route"] = _route_cfg
            plan_data["model_route"] = _route_cfg
            if _route_cfg.get("model"):
                agent_context.setdefault("model", _route_cfg["model"])
                agent_context.setdefault(
                    "temperature",
                    _route_cfg.get("temperature", 0.1),
                )
        except Exception as _pre_exc:
            logger.debug(f"[pre-plan] clarify/model_router skipped: {_pre_exc}")

        try:
            _sla_sec = plan_data.get("sla_timeout_seconds")
            _sla_timeout_ms = (
                float(_sla_sec) * 1000
                if isinstance(_sla_sec, (int, float)) and _sla_sec > 0
                else None
            )
            tiered_result = await build_plan_tiered(
                user_query=user_query,
                complexity_level=complexity_level,
                plan_type=plan_type,
                primary_agent=primary_agent,
                sub_agents=sub_agents,
                need_verify=need_verify,
                plan_memory_match_enabled=plan_data.get("plan_memory_match_enabled", True),
                fixed_template_enabled=plan_data.get("fixed_template_enabled", True),
                strict_compile=plan_data.get("strict_compile", True),
                sla_timeout_ms=_sla_timeout_ms,
            )
        except Exception as compile_exc:
            logger.error(f"[Plan] strict compilation failed, escalating: {compile_exc}")
            await event_bus.publish(
                run_id,
                "plan_compilation_failed",
                {"error": str(compile_exc), "phase": "plan_strict_compile"},
            )
            raise
        dag_plan = tiered_result["plan"]
        plan_source = tiered_result.get("source", "fixed_template")
        plan_data["plan_source"] = plan_source
        plan_data["matched_plan_id"] = tiered_result.get("matched_plan_id")
        plan_data["similarity"] = tiered_result.get("similarity")

        _nodes = dag_plan.nodes if dag_plan is not None else []
        _waves = dag_plan.waves if dag_plan is not None else []
        _verify_node_id = (
            dag_plan.verify_node.node_id
            if (dag_plan is not None and dag_plan.verify_node)
            else None
        )
        dag_span.set_attribute("node_count", len(_nodes))
        dag_span.set_attribute("wave_count", len(_waves))
        dag_span.set_attribute("plan_source", plan_source)
        dag_span.add_event("dag_plan_built", {"nodes": len(_nodes), "waves": len(_waves), "source": plan_source})

        try:
            await event_bus.publish(
            run_id,
            "dag_plan_built",
            {
                "plan_type": plan_type,
                "complexity_level": complexity_level,
                "complexity_confidence": plan_data.get("complexity_confidence", 0.5),
                "complexity_source": plan_data.get("complexity_source", "heuristic"),
                "total_waves": len(_waves),
                "total_nodes": len(_nodes),
                "verify_node": _verify_node_id,
                "primary_agent": primary_agent,
                "planner_source": getattr(dag_plan, "planner_source", None),
                "planner_reasoning": getattr(dag_plan, "planner_reasoning", None),
                "build_strategy": getattr(dag_plan, "build_strategy", None),
                "baseline_plan_id": getattr(dag_plan, "baseline_plan_id", None),
                "baseline_similarity": getattr(dag_plan, "baseline_similarity", None),
                "plan_source": plan_source,
                "matched_plan_id": tiered_result.get("matched_plan_id"),
                "similarity": tiered_result.get("similarity"),
                "compile_warnings": tiered_result.get("compile_warnings", []),
                "compile_errors": tiered_result.get("compile_errors", []),
            },
                )
        except Exception:
            pass

        for _cw in tiered_result.get("compile_warnings", []) or []:
            _cw_type = str(_cw).split(":", 1)[0].strip() or "unknown"
            metrics.incr(
                "agentportcore_plan_compile_warnings_total",
                labels={"type": _cw_type[:60]},
            )

        if ctx.is_cancelled():
            dag_span.set_attribute("cancelled_before_exec", True)
            return "", None

        # Phase 2 (Workflow-Led): 外壳节点 security_gate + approval
        from agentportcore.engine.domain.dynamic.services.workflow_nodes import (
            approval_node,
            security_gate_node,
        )

        gate_result = await security_gate_node(run_id=run_id, dag_plan=dag_plan)
        try:
            await event_bus.publish(
                run_id,
                "wf.security_gate",
                gate_result.to_dict(),
                namespace="wf",
            )
        except Exception:
            pass
        dag_span.set_attribute("risk_level", gate_result.risk_level)

        approval_result = await approval_node(
            run_id=run_id,
            risk_level=gate_result.risk_level,
            requester_uid=str(getattr(run, "uid", "system")),
        )
        try:
            await event_bus.publish(
                run_id,
                "wf.approval",
                approval_result.to_dict(),
                namespace="wf",
            )
        except Exception:
            pass
        if approval_result.status != "approved":
            logger.warning(
                f"[run_executor] run={run_id} approval rejected (risk={gate_result.risk_level})"
            )
            await event_bus.publish(
                run_id,
                "run_failed",
                {"error": f"Approval rejected: {approval_result.comment}", "risk_level": gate_result.risk_level},
                namespace="wf",
            )
            return f"[error] Approval rejected: risk_level={gate_result.risk_level}, comment={approval_result.comment}"

        # Phase 2 (Workflow-Led): SLA 守护节点启动
        from agentportcore.engine.domain.dynamic.services.sla_monitor import (
            SlaConfig,
            SlaMonitor,
            register_sla_monitor,
        )

        sla_timeout = plan_data.get("sla_timeout_seconds")
        sla_deadline = plan_data.get("sla_deadline")
        if sla_timeout or sla_deadline:
            sla_config = SlaConfig(
                deadline=sla_deadline,
                timeout_seconds=sla_timeout,
                on_timeout=plan_data.get("sla_on_timeout", "degrade"),
            )
            sla_monitor = SlaMonitor(run_id=run_id, sla_config=sla_config)
            register_sla_monitor(run_id, sla_monitor)
            await sla_monitor.start()
            try:
                await event_bus.publish(
                    run_id,
                    "wf.sla.started",
                    {"timeout_seconds": sla_timeout, "deadline": sla_deadline},
                    namespace="wf",
                )
            except Exception:
                pass

        # Phase 10: Federation Plan 自动路由
        _fed_handled = False
        try:
            from agentportcore.engine.config.settings import get_settings as _fed_gs
            _fed_settings = _fed_gs()
            if _fed_settings.enable_federated_plan_coordination:
                _fed_candidate_nodes = [
                    n for n in dag_plan.nodes
                    if getattr(n, "routing_metadata", None) and n.routing_metadata.get("candidate_engines")
                ]
                _fed_candidate_count = len(_fed_candidate_nodes)
                if _fed_candidate_count > 0:
                    dag_span.set_attribute("federation_candidate_nodes", _fed_candidate_count)
                    try:
                        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import (
                            FederationPlanDispatcher,
                        )
                        _fed_dispatcher = FederationPlanDispatcher()
                        _fed_result = await _fed_dispatcher.execute_distributed_plan(
                            dag_plan, run_id, agent_context
                        )
                        dag_span.set_attribute("federation_mode", True)
                        dag_span.set_attribute("federation_result", str(_fed_result))
                        await event_bus.publish(run_id, "federation_plan_dispatched", {
                            "federated": True,
                            "candidate_nodes": _fed_candidate_count,
                        })
                        _fed_handled = True
                    except Exception as _fed_exc:
                        logger.warning(f"[FederationPlan] auto-routing skipped, local fallback: {_fed_exc}")
        except Exception as _fed_outer:
            logger.debug(f"[FederationPlan] hook not available: {_fed_outer}")

        if _fed_handled:
            final_output = dag_plan.get("federated_output") if isinstance(dag_plan, dict) else getattr(dag_plan, "federated_output", None)
            return final_output or "[FederationPlan] distributed execution completed (local fallback empty)", None

        if plan_source == "swarm_v20":
            # tier3 兜底: 模板未命中/不适用 → 委托 Swarm V20 动态编排。
            # 仍复用融合外壳: security_gate/approval 已在前面串接,
            # quality_gate/closure 在后面共享执行 (仅 execute 阶段交给 Swarm)。
            final_output, dag_results = await _execute_swarm_v20_fused(
                run=run,
                run_id=run_id,
                user_query=user_query,
                agent_context=agent_context,
                ctx=ctx,
                dag_span=dag_span,
            )
        else:
            for n in dag_plan.nodes:
                await dag_state_repository.persist_node_state(run_id, n.node_id, "pending")

            async def _dag_run_handler(node: Any, inputs: dict) -> "TaskResult":
                await dag_state_repository.persist_node_state(run_id, node.node_id, "running")
                return await run_dag_node(
                    run_id=run_id,
                    node=node,
                    agent_context=agent_context,
                    inputs=inputs,
                    thread_id=f"{run.conversation_thread_id}:dag:{node.node_id}"
                    if run.conversation_thread_id
                    else f"dag:{node.node_id}",
                    uid=run.uid,
                )

            dag_results = await execute_dag_with_replan(
                run_id=run_id,
                plan=dag_plan,
                run_handler=_dag_run_handler,
                cancel_checker=lambda: ctx.is_cancelled(),
                agent_context={
                    **agent_context,
                    "user_query": plan_data.get("user_query", ""),
                    "instance_candidates": plan_data.get("instance_candidates"),
                    "complexity_level": complexity_level,
                    "primary_agent": primary_agent,
                    "uid": run.uid,
                },
            )

            final_output = await _stream_summarize_results(
                run_id=run_id,
                user_query=user_query,
                node_results=dag_results or {},
                ctx=ctx,
            )

            if dag_plan.verify_node and dag_plan.verify_node.status == "completed":
                verify_result = dag_plan.verify_node.result or {}
                await event_bus.publish(run_id, "verify_result", verify_result)

            dag_span.set_attribute("completed_node_count", len(dag_results or {}))

            try:
                await _record_dag_outcome_post_hooks(
                    dag_plan=dag_plan,
                    dag_results=dag_results,
                    run=run,
                    plan_data=plan_data,
                    run_id=run_id,
                    dag_span=dag_span,
                )
            except Exception as _hook_exc:
                logger.debug(f"[post-hooks] skipped: {_hook_exc}")

        # 交付前质量门控 (六维: completeness/relevance/format/safety/no_hallucination/token_budget)
        # 不通过时带着 qg_reasons 重新 synthesis 针对性修复, 最多 qg_max_iterations 次;
        # 达上限则标记 quality_degraded, 返回原始工具结果拼接 (而非坏答案).
        qg_violations: list[str] = []
        quality_degraded = False
        try:
            from agentportcore.engine.planning.quality_gate import (
                _load_quality_gate_config,
                quality_gate_check,
            )

            qg_plan = {
                "tasks": [
                    {"task_id": n.node_id, "depends_on": list(getattr(n, "depends_on", []) or [])}
                    for n in (dag_plan.nodes if dag_plan else [])
                ],
                "synthesis_task_id": None,
            }
            try:
                qg_max_iterations = int(
                    _load_quality_gate_config().get("max_iterations", 5)
                )
            except Exception:
                qg_max_iterations = 3
            qg_max_iterations = max(1, min(qg_max_iterations, 5))

            _node_recursion_exceeded = False
            for _nr_val in (dag_results or {}).values():
                _nr_meta = getattr(_nr_val, "metadata", None)
                if isinstance(_nr_meta, dict) and _nr_meta.get("recursion_exceeded"):
                    _node_recursion_exceeded = True
                    break

            for qg_iter in range(qg_max_iterations):
                if _node_recursion_exceeded:
                    quality_degraded = True
                    qg_violations = [
                        "[quality_gate] node reached recursion limit, output truncated; skipping repair retries"
                    ]
                    logger.warning(
                        f"[quality_gate] run={run_id} node recursion exceeded, "
                        f"skipping repair retries (degraded)"
                    )
                    try:
                        await event_bus.publish(
                            run_id,
                            "quality_gate_not_passed",
                            {"reasons": ["node recursion limit exceeded"], "degraded": True},
                        )
                    except Exception:
                        pass
                    metrics.incr(
                        "agentportcore_quality_gate_not_passed_total",
                        labels={"reason": "node_recursion_limit"},
                    )
                    break
                if plan_source == "swarm_v20":
                    qg_passed = bool((final_output or "").strip())
                    qg_reasons = [] if qg_passed else ["swarm_v20 produced empty output"]
                    if qg_passed:
                        logger.info(
                            f"[quality_gate] run={run_id} swarm_v20 path: "
                            f"DAG structure gate skipped (output_len={len(final_output or '')})"
                        )
                        break
                    quality_degraded = True
                    qg_violations = [f"[quality_gate] {r}" for r in qg_reasons]
                    logger.warning(
                        f"[quality_gate] run={run_id} swarm_v20 produced empty output, degraded"
                    )
                    try:
                        await event_bus.publish(
                            run_id, "quality_gate_not_passed",
                            {"reasons": qg_reasons, "degraded": True},
                        )
                    except Exception:
                        pass
                    for _r in qg_reasons:
                        metrics.incr(
                            "agentportcore_quality_gate_not_passed_total",
                            labels={"reason": str(_r)[:80]},
                        )
                    break
                qg_state = {
                    "run_id": run_id,
                    "final_answer": final_output or "",
                    "iteration": qg_iter,
                    "resource_conflicts": [],
                }
                qg_passed, qg_reasons = quality_gate_check(
                    state=qg_state,
                    plan=qg_plan,
                    task_results=dag_results or {},
                )
                if qg_passed:
                    break
                if qg_iter < qg_max_iterations - 1:
                    logger.warning(
                        f"[quality_gate] run={run_id} iter={qg_iter} not passed, "
                        f"repairing: {qg_reasons}"
                    )
                    try:
                        final_output = await _stream_summarize_results(
                            run_id=run_id,
                            user_query=user_query,
                            node_results=dag_results or {},
                            ctx=ctx,
                            repair_hints=qg_reasons,
                            current_answer=final_output,
                        )
                    except Exception as _repair_exc:
                        logger.debug(
                            f"[quality_gate] repair synthesis failed: {_repair_exc}"
                        )
                        break
                    continue
                # 达上限: 标记 quality_degraded, 返回原始工具结果拼接 (而非坏答案)
                quality_degraded = True
                qg_violations = [f"[quality_gate] {r}" for r in qg_reasons]
                logger.warning(
                    f"[quality_gate] run={run_id} max iterations reached, "
                    f"quality_degraded: {qg_reasons}"
                )
                try:
                    await event_bus.publish(
                        run_id,
                        "quality_gate_not_passed",
                        {"reasons": qg_reasons, "degraded": True},
                    )
                except Exception:
                    pass
                for _r in qg_reasons:
                    metrics.incr(
                        "agentportcore_quality_gate_not_passed_total",
                        labels={"reason": str(_r)[:80]},
                    )
                try:
                    _degraded_out = await _produce_degraded_output(
                        run=run,
                        run_id=run_id,
                        user_query=user_query,
                        dag_results=dag_results,
                        primary_agent=primary_agent,
                        agent_context=agent_context,
                    )
                    if _degraded_out and _degraded_out.strip():
                        final_output = _degraded_out
                except Exception:
                    pass
                break
        except Exception as _qg_exc:
            logger.debug(f"[quality_gate] check skipped: {_qg_exc}")

        # Phase 2 (Workflow-Led): 合规闭环节点
        sla_degraded = False
        try:
            from agentportcore.engine.domain.dynamic.services.sla_monitor import (
                get_sla_monitor,
            )
            from agentportcore.engine.domain.dynamic.services.workflow_nodes import (
                closure_node,
            )

            _sla_mon = get_sla_monitor(run_id)
            sla_degraded = bool(_sla_mon and getattr(_sla_mon, "degraded", False))
            was_cancelled = ctx.is_cancelled()

            if sla_degraded:
                # SLA degrade: 复用已完成节点部分结果产出降级输出, 标记 completed + degraded (非失败终态)
                run_status_for_closure = "completed"
                closure_violations = list(qg_violations)
                if not (final_output and final_output.strip()):
                    final_output = await _produce_degraded_output(
                        run=run,
                        run_id=run_id,
                        user_query=user_query,
                        dag_results=dag_results,
                        primary_agent=primary_agent,
                        agent_context=agent_context,
                    )
            elif was_cancelled:
                run_status_for_closure = "sla_timeout"
                closure_violations = list(qg_violations)
                closure_violations.append("SLA timeout exceeded")
            else:
                run_status_for_closure = "completed"
                closure_violations = list(qg_violations)

            compliance = await closure_node(
                run_id=run_id,
                run_status=run_status_for_closure,
                final_output=final_output,
                compliance_violations=closure_violations or None,
                degraded=sla_degraded or quality_degraded,
            )
            await event_bus.publish(
                run_id,
                "wf.closure",
                compliance.to_dict(),
                namespace="wf",
            )
        except Exception as _closure_exc:
            logger.debug(f"[closure] skipped: {_closure_exc}")

        dag_run_result = _build_dag_run_result(
            run=run,
            dag_plan=dag_plan,
            dag_results=dag_results,
            user_query=user_query,
            success=True,
        )
        if dag_run_result is not None and sla_degraded:
            dag_run_result["degraded"] = True
        return final_output, dag_run_result
    except Exception as exc:
        dag_span.record_exception(exc)
        if dag_plan is not None:
            try:
                failed_dag_run_result = _build_dag_run_result(
                    run=run,
                    dag_plan=dag_plan,
                    dag_results=dag_results,
                    user_query=user_query,
                    success=False,
                )
                setattr(exc, "dag_run_result", failed_dag_run_result)
            except Exception as _build_exc:
                logger.debug(f"build failed dag_run_result skipped: {_build_exc}")
        raise
    finally:
        dag_span.end()
        tracer.end_span(dag_span)


def _build_dag_run_result(
    *,
    run: Any,
    dag_plan: Any,
    dag_results: dict | None,
    user_query: str,
    success: bool,
) -> dict[str, Any]:
    """将 DAG 执行结果转换为记忆蒸馏所需的结构。"""
    try:
        node_map = {n.node_id: n for n in getattr(dag_plan, "nodes", []) or []}
        ordered_node_ids: list[str] = []
        for wave in getattr(dag_plan, "waves", []) or []:
            for nid in wave:
                if nid not in ordered_node_ids:
                    ordered_node_ids.append(nid)
        for nid in node_map:
            if nid not in ordered_node_ids:
                ordered_node_ids.append(nid)

        steps: list[dict[str, Any]] = []
        from agentportcore.engine.domain.entities.task_result import task_result_to_text
        for nid in ordered_node_ids:
            node = node_map.get(nid)
            if node is None:
                continue
            steps.append({
                "node_id": nid,
                "agent_slug": getattr(node, "agent_slug", ""),
                "description": getattr(node, "description", "") or nid,
                "result": task_result_to_text((dag_results or {}).get(nid, "")),
            })

        plan_graph = {
            "plan_type": getattr(dag_plan, "plan_type", "dag"),
            "complexity_level": getattr(dag_plan, "complexity_level", "L2"),
            "nodes": [
                {
                    "id": n.node_id,
                    "agent_slug": getattr(n, "agent_slug", ""),
                    "label": getattr(n, "description", "") or n.node_id,
                    "depends_on": list(getattr(n, "depends_on", []) or []),
                }
                for n in getattr(dag_plan, "nodes", []) or []
            ],
            "waves": [list(w) for w in getattr(dag_plan, "waves", []) or []],
        }

        return {
            "user_query": user_query,
            "trigger": user_query,
            "steps": steps,
            "plan_graph": plan_graph,
            "success": success,
            "agent_slug": getattr(run, "agent_slug", ""),
            "run_id": str(getattr(run, "id", "")),
        }
    except Exception as exc:
        logger.debug(f"_build_dag_run_result failed: {exc}")
        return {"user_query": user_query, "success": success}


async def _record_dag_outcome_post_hooks(
    *,
    dag_plan: Any,
    dag_results: dict | None,
    run: Any,
    plan_data: dict,
    run_id: str,
    dag_span: Any,
) -> None:
    """Phase 4+5: DAG 执行后写入 CapabilityGraph + PlanMemory (默认关闭)."""
    try:
        from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
        from agentportcore.engine.domain.dynamic.services.plan_memory import get_plan_memory
    except Exception:
        return

    cap_graph = get_capability_graph()
    if cap_graph is not None and dag_results:
        try:
            failed_nodes = dag_results.get("__failed__", [])
            failed_set = set(failed_nodes) if isinstance(failed_nodes, list) else set()
            for node in dag_plan.nodes:
                nid = node.node_id
                success = nid in dag_results and nid not in failed_set
                latency = float(dag_span.attributes.get("node_" + nid + "_latency_ms", 0) or 0)
                cap_graph.record_execution(
                    slug=node.agent_slug,
                    instance_id=getattr(node, "config_instance_id", None),
                    success=success,
                    latency_ms=latency,
                )
        except Exception as _cg_exc:
            logger.warning(f"[capability_graph] record failed: {_cg_exc}")
            try:
                from agentportcore.engine.infrastructure import metrics as _m
                _m.incr("agentportcore_capability_graph_store_failed", labels={})
            except Exception:
                pass

    plan_mem = get_plan_memory()
    if plan_mem is not None:
        try:
            user_query = plan_data.get("user_query", "") or getattr(run, "input_payload", {}).get("message", "")
            if user_query:
                completed = sum(1 for n in dag_plan.nodes if n.node_id in dag_results) if dag_results else 0
                success_rate = completed / len(dag_plan.nodes) if dag_plan.nodes else 0.0
                latency = float(dag_span.attributes.get("total_latency_ms", 0) or 0)
                matched_plan_id = plan_data.get("matched_plan_id")
                if matched_plan_id:
                    ok = await plan_mem.apply_feedback_async(str(matched_plan_id), success_rate)
                    if ok:
                        metrics.incr("agentportcore_plan_memory_feedback_applied")
                    else:
                        logger.debug("[plan_memory] apply_feedback skipped (retriever unavailable)")
                else:
                    await plan_mem.store(
                        query=user_query[:2000],
                        dag_plan=dag_plan,
                        success=success_rate >= 0.5,
                        latency_ms=latency,
                    )
        except Exception as _pm_exc:
            logger.warning(f"[plan_memory] store failed: {_pm_exc}")
            try:
                from agentportcore.engine.infrastructure import metrics as _m
                _m.incr("agentportcore_plan_memory_store_failed", labels={})
            except Exception:
                pass