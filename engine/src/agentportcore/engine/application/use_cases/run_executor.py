from __future__ import annotations

import json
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
from agentportcore.engine.application.use_cases.agent_stream_service import (
    reset_token_usage_accumulation,
    snapshot_token_usage,
    start_token_usage_accumulation,
)
from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan
from agentportcore.engine.application.use_cases.dag_plan import (
    build_plan_from_query,
    build_plan_tiered,
)
from agentportcore.engine.application.use_cases.main_skeleton_runner import (
    MainSkeletonRunner,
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
    from agentportcore.engine.domain.entities.task_result import TaskResult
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
        attributes={"run_type": str(run.run_type), "complexity_level": str(run.complexity_level)},
    ):
        _run_id_token = _current_run_id.set(run_id)
        _langfuse_token = enter_langfuse_run_trace(
            run_id,
            user_id=run.uid or None,
            session_id=str(run.conversation_thread_id) if run.conversation_thread_id else None,
            tags=[
                t
                for t in (
                    run.agent_slug,
                    f"run_type:{getattr(run.run_type, 'value', run.run_type)}",
                    f"complexity:{getattr(run.complexity_level, 'value', run.complexity_level)}",
                )
                if t
            ],
            trace_name=f"run.{run.agent_slug}" if run.agent_slug else "run",
            metadata={
                "project_id": str(run.project_id) if run.project_id else None,
                "run_type": str(run.run_type),
                "complexity": str(run.complexity_level),
            },
        )
        # 7.18 委托授权: 四层门通过后建立 delegator_uid + acting_agent_id 绑定上下文
        from agentportcore.engine.infrastructure.authz.delegation import (
            current_acting_agent_id,
            current_delegator_uid,
        )
        _delegator_token = None
        _agent_token = None
        _token_acc_token: Any = None
        _token_acc: dict | None = None
        _terminal_status: str | None = None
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
                _terminal_status = "failed"
                await lease_manager.mark_run_terminal(
                    run_id,
                    "failed",
                    error_type="SecurityViolation",
                    error_message=f"Security check failed at level {security_result.level}",
                )
                await event_bus.publish(
                    run_id,
                    "run_failed",
                    {"error": "Security violation", "duration_ms": int((time.time() - _run_start) * 1000)},
                )
                return

            # 7.18 委托授权: 四层门通过后建立 delegator_uid + acting_agent_id 绑定,
            # 后续 MCP/沙箱/资源访问经 ContextVar 自动透传, 端口签名不变 (业务零改动)
            if run.instance_id:
                _delegator_token = current_delegator_uid.set(run.uid)
                _agent_token = current_acting_agent_id.set(str(run.instance_id))

            checkpoint_thread_id = run.checkpoint_thread_id or (
                str(run.conversation_thread_id) if run.conversation_thread_id else None
            )
            current = await run_repository.get(run_id)
            if current and current.checkpoint_thread_id is None and checkpoint_thread_id:
                await run_repository.update_checkpoint_thread_id(run_id, checkpoint_thread_id)

            await event_bus.publish(
                run_id,
                "run_started",
                {"run_type": str(run.run_type), "started_at": int(time.time() * 1000)},
            )

            _token_acc_token, _token_acc = start_token_usage_accumulation()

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
                from agentportcore.engine.application import deps

                current_query = str(agent_context.get("query", "") or input_data.get("message", ""))
                wm = await deps.memory_orchestration.build_context(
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

            reasoning_parts: list[str] = []
            process_steps: list[dict[str, Any]] = []

            def _capture_stream_meta(event_type: Any, payload: Any) -> None:
                if isinstance(payload, dict) and event_type == "reasoning_stream":
                    _c = payload.get("content")
                    if _c:
                        reasoning_parts.append(str(_c))
                elif isinstance(payload, dict) and event_type == "tool_start":
                    process_steps.append(
                        {
                            "type": "tool",
                            "title": str(payload.get("tool_name") or "tool"),
                            "detail": json.dumps(payload.get("args") or {}, ensure_ascii=False)[:300],
                            "status": "running",
                            "started_at_ms": int(time.time() * 1000),
                        }
                    )
                elif isinstance(payload, dict) and event_type == "tool_end":
                    _name = str(payload.get("tool_name") or "tool")
                    for _s in reversed(process_steps):
                        if _s.get("status") == "running" and _s.get("title") == _name:
                            _s["status"] = "done"
                            _s["duration_ms"] = int(time.time() * 1000) - int(_s.get("started_at_ms") or 0)
                            _out = payload.get("output")
                            if _out:
                                _s["detail"] = f"{_s.get('detail', '')} → {str(_out)[:200]}"
                            break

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
                    "[run_executor] plan_type=handoff (old SwarmRouter v1) → redirecting to SwarmAgent "
                    "(DEPRECATED since 2026-11-03)"
                )
                run.agent_slug = "SwarmAgent"
                agent_context["plan_type"] = None
                async for event in stream_agent_with_cancel(run, messages, ctx, agent_context):
                    if event is None:
                        continue
                    event_type, payload, thread_id, output_snippet = event
                    _capture_stream_meta(event_type, payload)
                    if output_snippet:
                        final_output = output_snippet
                    await event_bus.publish(run_id, event_type, payload, thread_id=thread_id)
                    if ctx.is_cancelled():
                        break
            else:
                use_swarm = bool(agent_context.get("use_swarm", False))
                if use_swarm and run.agent_slug != "SwarmAgent":
                    logger.warning(
                        f"[run_executor] use_swarm=True on {run.agent_slug} → redirecting to SwarmAgent "
                        f"(old SwarmRouter v1 is DEPRECATED since 2026-11-03)"
                    )
                    run.agent_slug = "SwarmAgent"
                    agent_context["use_swarm"] = False
                async for event in stream_agent_with_cancel(run, messages, ctx, agent_context):
                        if event is None:
                            continue
                        event_type, payload, thread_id, output_snippet = event
                        _capture_stream_meta(event_type, payload)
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

            if is_user_cancel or (ctx.lease_lost and not has_output):
                _terminal_status = "cancelled"
                await lease_manager.mark_run_terminal(run_id, "cancelled")
                await event_bus.publish(
                    run_id,
                    "run_cancelled",
                    {"duration_ms": int((time.time() - _run_start) * 1000)},
                )
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "cancelled"})
            else:
                if ctx.lease_lost and has_output:
                    logger.info(
                        f"run {run_id} lease lost but output generated ({len(final_output)} chars), "
                        "marking as completed"
                    )
                _terminal_status = "completed"
                await lease_manager.mark_run_terminal(
                    run_id,
                    "completed",
                    output_preview=final_output[:500],
                    token_usage=snapshot_token_usage(_token_acc),
                )
                await event_bus.publish(
                    run_id,
                    "run_completed",
                    {
                        "output_preview": final_output[:500],
                        "degraded": sla_degraded,
                        "duration_ms": int(_duration * 1000),
                    },
                )
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "completed"})
                if sla_degraded:
                    metrics.incr("agentportcore_sla_degrade_triggered", labels={"agent": run.agent_slug})
                conv_thread = str(run.conversation_thread_id) if run.conversation_thread_id else ""
                if conv_thread and final_output:
                    _extra_meta: dict[str, Any] = {"duration_ms": int(_duration * 1000)}
                    _thinking = "".join(reasoning_parts).strip()
                    if _thinking:
                        _extra_meta["thinking"] = _thinking
                    if process_steps:
                        for _s in process_steps:
                            _s.pop("started_at_ms", None)
                        _extra_meta["process_steps"] = process_steps
                    await persist_assistant_message(conv_thread, run.uid, final_output, extra_metadata=_extra_meta)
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
                    from agentportcore.engine.application import deps

                    if deps.memory_orchestration.is_enabled:
                        run_result = {
                            "conversation": [
                                {"role": "user", "content": str((run.input_payload or {}).get("message", ""))},
                                {"role": "assistant", "content": final_output},
                            ],
                            "agent_slug": run.agent_slug,
                            "run_output": final_output,
                        }
                        await deps.memory_orchestration.consolidate_after_run(
                            run_id=run_id,
                            run_result=run_result,
                            success=True,
                            dag_run_result=dag_run_result,
                            uid=run.uid,
                        )
                except Exception as mem_exc:
                    logger.error(f"run {run_id} memory consolidation error: {mem_exc}")
        except Exception as exc:
            import traceback as _tb
            _tb_str = _tb.format_exc()
            logger.error("run {} execution error: {}\n{}", run_id, repr(exc), _tb_str)
            metrics.observe("agentportcore_run_duration_seconds", time.time() - _run_start)
            metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "failed"})
            _terminal_status = "failed"
            await lease_manager.mark_run_terminal(
                run_id,
                "failed",
                error_type=type(exc).__name__,
                error_message=(str(exc)[:500] + "\n---TB---\n" + _tb_str[-1500:]),
                token_usage=snapshot_token_usage(_token_acc),
            )
            failed_step = await step_tracer.create_step(
                run_id,
                StepType.RUN_FAILED,
                agent_id=run.agent_slug,
                input_data={"error_type": type(exc).__name__, "error_message": str(exc)[:500]},
            )
            await step_tracer.complete_step(failed_step, status="failed", error_message=str(exc)[:2000])
            await event_bus.publish(
                run_id,
                "run_failed",
                {"error": str(exc)[:500], "duration_ms": int((time.time() - _run_start) * 1000)},
            )

            try:
                from agentportcore.engine.application import deps

                if deps.memory_orchestration.is_enabled:
                    failed_dag_run_result = getattr(exc, "dag_run_result", None)
                    run_result = {
                        "conversation": [
                            {"role": "user", "content": str((run.input_payload or {}).get("message", ""))},
                            {"role": "assistant", "content": f"[error] {type(exc).__name__}: {str(exc)[:2000]}"},
                        ],
                        "agent_slug": run.agent_slug,
                        "run_output": "",
                    }
                    await deps.memory_orchestration.consolidate_after_run(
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
            # 7.18 清理委托上下文, 避免泄漏到后续请求 (ContextVar 必须 reset)
            if _delegator_token is not None:
                current_delegator_uid.reset(_delegator_token)
            if _agent_token is not None:
                current_acting_agent_id.reset(_agent_token)
            if _token_acc_token is not None:
                metrics.record_token_usage(snapshot_token_usage(_token_acc), run_id=run_id)
                reset_token_usage_accumulation(_token_acc_token)
            try:
                metrics.end_run(run_id, _terminal_status or "failed")
            except Exception as _me:
                logger.debug(f"run {run_id} metrics.end_run error: {_me}")

    try:
        from agentportcore.engine.config.settings import get_settings

        if get_settings().auto_eval_otel_enabled:
            from agentportcore.evaluation import eval_engine

            eval_engine.evaluate_run_otel(run_id)
    except Exception as _ae:
        logger.debug(f"run {run_id} auto otel eval error: {_ae}")


async def _setup_tenant_isolation(*, run_id: str, uid: str) -> None:
    """设置租户隔离上下文 (RLS).

    fail-close: 设置失败时记录告警、发布安全事件, 然后重新抛出异常终止 run,
    避免在隔离失效的情况下继续执行 (实施方案 7.7.2).
    sqlite/dev 环境下 set_rls_user 为 no-op, 不会触发此路径.
    """
    try:
        await security_gateway.set_rls_user(uid)
    except Exception as exc:
        logger.error(
            f"RLS user setup FAILED for run={run_id}, uid={uid}: {exc}. "
            f"Tenant isolation compromised — aborting run (fail-close).",
            exc_info=True,
        )
        metrics.incr("agentportcore_run_security_violation", labels={"level": "rls_setup"})
        try:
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
        except Exception:
            pass
        raise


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
        "All swarm execution goes through SwarmAgent → build_swarm_graph() → LangGraph Send + Command.PARENT."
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
    _last_finish: str | None = None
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
            _meta = getattr(chunk, "response_metadata", None) or {}
            _fr = _meta.get("finish_reason")
            if _fr:
                _last_finish = _fr
    except Exception as exc:
        logger.error(f"[summarize] stream failed: {exc}")
        if not full_content:
            fallback = "\n\n".join(f"## {nid}\n{out}" for nid, out in valid_items)
            await event_bus.publish(run_id, "assistant_message", {"content": fallback, "role": "assistant"})
            return fallback

    await _flush()

    if ctx.is_cancelled():
        return full_content

    if _last_finish == "length" and full_content:
        from agentportcore.engine.infrastructure.llm_gateway.continuation import (
            continue_if_length_truncated,
        )

        async def _emit_cont(delta: str) -> None:
            nonlocal _batch, _last_flush
            _batch += delta
            if (_time.monotonic() - _last_flush) >= _flush_interval:
                await _flush()

        full_content = await continue_if_length_truncated(
            full_content, finish_reason=_last_finish, model=llm, emit=_emit_cont
        )
        await _flush()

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

    async def _gc_run_handler(node: Any, inputs: dict) -> TaskResult:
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
        "All swarm execution goes through SwarmAgent → build_swarm_graph() → LangGraph Send + Command.PARENT."
    )

async def _execute_swarm_fused(
    *,
    run,
    run_id: str,
    user_query: str,
    agent_context: dict,
    ctx,
    dag_span,
) -> tuple[str, dict[str, Any]]:
    """tier3 兜底执行: 委托 Swarm 动态编排, 仅承担融合外壳的 execute 阶段。

    security_gate/approval 由调用方在前置串接, quality_gate/closure 由调用方在
    后置共享执行; 本函数只负责把 execute 交给 SwarmAgent 并收集最终输出。
    """
    _original_agent_slug = run.agent_slug
    run.agent_slug = "SwarmAgent"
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
            dag_span.set_attribute("swarm_fused", True)
        except Exception:
            pass

    if final_output and final_output.strip():
        try:
            await event_bus.publish(
                run_id, "assistant_message", {"content": final_output, "role": "assistant"}
            )
        except Exception:
            pass

    dag_results: dict[str, Any] = {"swarm": {"final_output": final_output}}
    logger.info(
        f"[swarm_fused] run={run_id} delegated to SwarmAgent, output_len={len(final_output)}"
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
    runner = MainSkeletonRunner(
        run=run,
        run_id=run_id,
        plan_type=plan_type,
        agent_context=agent_context,
        ctx=ctx,
    )
    return await runner.run()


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