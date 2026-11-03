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
)
from agentportcore.engine.application.use_cases.memory_service import (
    memory_orchestrator,
    post_run_memory_consolidation,
)
from agentportcore.engine.application.use_cases.run_support import (
    _compute_manifest,
    _load_run,
    _persist_manifest,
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

    from agentportcore.engine.infrastructure.observability.otel_tracer import RunTraceContext

    async with RunTraceContext(
        run_id=run_id,
        agent_slug=run.agent_slug,
        attributes={"run_type": str(run.run_type)},
    ):
        ctx = lease_manager.create_run_context(run_id)
        _run_start = time.time()
        metrics.start_run(run_id)

        try:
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

            messages = await build_langchain_messages(run)
            await event_bus.publish(
                run_id,
                "run_input",
                {"message_count": len(messages), "preview": messages[-1].content[:200] if messages else ""},
            )

            input_data = run.input_payload or {}
            agent_context = input_data.get("agent_context", {}) if isinstance(input_data, dict) else {}

            manifest, fingerprint = await _compute_manifest(run.agent_slug, agent_context)
            await _persist_manifest(run_id, manifest, fingerprint)

            plan_type = run.plan_type or agent_context.get("plan_type")
            final_output = ""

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
                final_output = await _execute_dag_plan(
                    run=run,
                    run_id=run_id,
                    plan_type=plan_type,
                    agent_context=agent_context,
                    ctx=ctx,
                )
            elif plan_type and plan_type == "handoff":
                final_output = await _execute_handoff_plan(
                    run=run,
                    run_id=run_id,
                    messages=messages,
                    ctx=ctx,
                    agent_context=agent_context,
                )
            else:
                use_swarm = bool(agent_context.get("use_swarm", False))
                if use_swarm:
                    final_output = await _execute_swarm_run(
                        run=run,
                        run_id=run_id,
                        messages=messages,
                        ctx=ctx,
                        agent_context=agent_context,
                    )
                else:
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
                logger.warning(f"run {run_id} lease lost during execution")
                metrics.observe("agentportcore_run_duration_seconds", time.time() - _run_start)
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "lease_lost"})
                return

            _duration = time.time() - _run_start
            metrics.observe("agentportcore_run_duration_seconds", _duration)

            if ctx.is_cancelled():
                await lease_manager.mark_run_terminal(run_id, "cancelled")
                await event_bus.publish(run_id, "run_cancelled", {})
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "cancelled"})
            else:
                await lease_manager.mark_run_terminal(
                    run_id,
                    "completed",
                    output_preview=final_output[:500],
                )
                await event_bus.publish(run_id, "run_completed", {"output_preview": final_output[:500]})
                metrics.incr("agentportcore_run_result", labels={"agent": run.agent_slug, "result": "completed"})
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
                        await post_run_memory_consolidation(
                            run_id,
                            final_output,
                            memory_scope=run.input_payload.get("memory_scope", "semantic")
                            if isinstance(run.input_payload, dict)
                            else "semantic",
                        )
                except Exception as mem_exc:
                    logger.error(f"run {run_id} memory consolidation error: {mem_exc}")
        except Exception as exc:
            logger.error(f"run {run_id} execution error: {exc}", exc_info=True)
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
        finally:
            await ctx.close()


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
    """⚠️ DEPRECATED: 旧 SwarmRouter v1 handoff 路径 (Phase 10).

    仅当 agent_context["use_swarm"]=True 时走此路径.
    swarm_v20_mode=on 时 core.py 已将 agent_slug 替换为 SwarmV20Agent,
    由 SwarmV20Agent 走 build_swarm_graph() 独立执行链路, 不再调此函数.

    建议迁移路径:
    旧: run_executor._execute_swarm_run → swarm.router.swarm_router.run_swarm()
    新: SwarmV20Agent → build_swarm_graph() → LangGraph Send/Command.PARENT
    """
    """Swarm handoff 执行路径.

    使用 SwarmRouter.run_swarm() 支持多 Agent 去中心化 handoff:
    1. 注册 agent_registry 中所有 is_subagent_capable 的骨架
    2. 从 run.agent_slug 开始执行
    3. 检测输出是否为 handoff payload - 是则切换 agent 继续
    4. 保留完整 messages 上下文
    """
    from agentportcore.engine.agents.base import BaseAgent
    from agentportcore.engine.agents.registry import agent_registry
    from agentportcore.engine.agents.swarm.router import swarm_router

    max_handoffs = int(agent_context.get("max_handoffs", 5))

    if not swarm_router.list_agents():
        try:
            for info in agent_registry.get_all():
                slug = info.get("id") or info.get("slug")
                if not slug:
                    continue
                cls = agent_registry.get_agent(slug)
                if cls is not None and isinstance(cls, type) and issubclass(cls, BaseAgent):
                    instance = cls()
                    swarm_router.register_agent(instance)
        except Exception as reg_exc:
            logger.warning(f"SwarmRouter agent registration failed: {reg_exc}")

    start_agent_id = run.agent_slug
    if start_agent_id not in swarm_router.list_agents():
        try:
            cls = agent_registry.get_agent(start_agent_id)
            if cls is not None and isinstance(cls, type) and issubclass(cls, BaseAgent):
                swarm_router.register_agent(cls())
        except Exception:
            pass

    await event_bus.publish(
        run_id,
        "handoff_start",
        {"start_agent": start_agent_id, "max_handoffs": max_handoffs},
    )

    try:
        result = await swarm_router.run_swarm(
            start_agent_id=start_agent_id,
            messages=messages,
            context=agent_context,
            max_handoffs=max_handoffs,
        )
    except Exception as exc:
        logger.error(f"Swarm run_swarm failed for run {run_id}: {exc}")
        await event_bus.publish(run_id, "handoff_failed", {"error": str(exc)[:500]})
        return ""

    handoff_history = result.get("handoff_history", [])
    for h in handoff_history:
        await event_bus.publish(
            run_id,
            "handoff_transfer",
            {
                "from": h.get("from"),
                "to": h.get("to"),
                "reason": h.get("reason", "")[:200],
            },
        )

    await event_bus.publish(
        run_id,
        "handoff_complete",
        {
            "final_agent": result.get("final_agent"),
            "handoff_count": result.get("handoff_count", 0),
            "handoff_history": handoff_history,
        },
    )

    return str(result.get("output", ""))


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

    async def _gc_run_handler(node: Any, inputs: dict) -> str:
        from agentportcore.engine.agents.registry import agent_registry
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
            return f"[ERROR] agent not registered: {node.agent_slug}"

        try:
            graph = await target_agent.get_graph(context=agent_context)
        except Exception as exc:
            return f"[ERROR] graph build failed for {node.agent_slug}: {exc}"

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
            full_content = f"[ERROR] agent invocation failed: {exc}"

        return full_content

    executor = GroupChatExecutor()
    gc_result = await executor.execute(
        run_id=run_id,
        plan=dag_plan,
        run_handler=_gc_run_handler,
        cancel_checker=lambda: ctx.is_cancelled(),
    )

    chat_history = gc_result.pop("_group_chat_history", [])
    lines: list[str] = ["## Group Chat 讨论记录"]
    for entry in chat_history:
        lines.append(f"\n### [{entry.get('speaker', 'unknown')}] Round {entry.get('round', '?')}")
        lines.append(str(entry.get("content", "")))
    final_output = "\n".join(lines) if lines else ""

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
    """Handoff 执行路径 (plan_type='handoff').

    委托给 SwarmRouter.run_swarm(), 支持多 Agent 去中心化 handoff.
    语义上与 use_swarm=True 等价, 但由 MetaRouter 显式决策触发.
    """
    return await _execute_swarm_run(
        run=run,
        run_id=run_id,
        messages=messages,
        ctx=ctx,
        agent_context=agent_context,
    )


async def _execute_dag_plan(
    *,
    run,
    run_id: str,
    plan_type: str,
    agent_context: dict,
    ctx: RunContext,
) -> str:
    plan_data = run.plan_data or {}
    complexity_level = plan_data.get("complexity_level", "L3")
    primary_agent = plan_data.get("primary_agent", run.agent_slug)
    sub_agents = plan_data.get("sub_agents")
    need_verify = plan_data.get("need_verify", plan_type == "full_orchestration")

    dag_span = tracer.start_span(
        f"dag_plan.{plan_type}",
        attributes={
            "plan_type": plan_type,
            "complexity_level": complexity_level,
            "primary_agent": primary_agent,
            "verify_phase": need_verify,
        },
    )
    try:
        _dag_plan: Any = None
        try:
            from agentportcore.engine.config.settings import get_settings as _gs6
            from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2 as _BP6
            _s6 = _gs6()
            _uq6 = plan_data.get("user_query", "")
            if _s6.enable_llm_native_planner and _uq6:
                _np = await _BP6().build_native_plan(_uq6, complexity_level=complexity_level)
                if _np is not None and len(_np.nodes) > 0:
                    _dag_plan = _np
                    dag_span.set_attribute("planner_source", "native_llm")
                    logger.info(
                        f"[Phase6 NativePlanner] generated DAG: "
                        f"{len(_dag_plan.nodes)} nodes, waves={len(_dag_plan.waves)}"
                    )
        except Exception as _np_exc:
            logger.debug(f"[Phase6 NativePlanner] skipped, falling back: {_np_exc}")

        if _dag_plan is None:
            _dag_plan = build_plan_from_query(
                complexity_level=complexity_level,
                plan_type=plan_type,
                primary_agent=primary_agent,
                sub_agents=sub_agents,
                need_verify=need_verify,
            )
        dag_plan = _dag_plan

        # Phase 11: 启用 SupervisorLoop 时，用 PlannerAgent 替换单次 plan
        try:
            from agentportcore.engine.config.settings import get_settings as _gs11
            _s11 = _gs11()
            if getattr(_s11, "enable_supervisor_loop", False):
                from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
                _pa11 = PlannerAgent()
                _uq11 = plan_data.get("user_query", "")
                if _uq11:
                    _sv_state = await _pa11.run_supervisor_loop(
                        query=_uq11,
                        complexity_level=complexity_level,
                        baseline_plan=dag_plan,
                        ctx={"run_id": run_id},
                    )
                    if getattr(_sv_state, "final_plan", None) is not None:
                        dag_plan = _sv_state.final_plan
                        dag_span.set_attribute("planner_source", "phase11_supervisor_loop")
                        logger.info(
                            f"[Phase11 SupervisorLoop] final_plan: "
                            f"{len(getattr(dag_plan, 'nodes', []) or [])} nodes"
                        )
                        try:
                            await event_bus.publish(run_id, "phase11_supervisor_final_plan", {
                                "nodes": len(getattr(dag_plan, "nodes", []) or []),
                                "waves": len(getattr(dag_plan, "waves", []) or []),
                                "planner_source": "phase11_supervisor_loop",
                            })
                        except Exception:
                            pass
        except Exception as _pa_exc:
            logger.debug(f"[Phase11 SupervisorLoop] skipped, using baseline plan: {_pa_exc}")

        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2

            _s = _gs()
            _uq = plan_data.get("user_query", "")
            _ic = plan_data.get("instance_candidates")
            _cc = plan_data.get("complexity_confidence", 0.5)
            _cs = plan_data.get("complexity_source", "heuristic")

            if _s.enable_plan_memory and _uq:
                try:
                    _mem_plan = await DagPlanBuilderV2().build_with_plan_memory(
                        dag_plan,
                        user_query=_uq,
                    )
                    if _mem_plan is not None and len(_mem_plan.nodes) > 0:
                        dag_plan = _mem_plan
                        logger.info(
                            f"[PlanMemory] using baseline-plan: "
                            f"{len(dag_plan.nodes)} nodes, waves={len(dag_plan.waves)}"
                        )
                except Exception as _pm_exc:
                    logger.debug(f"[PlanMemory] refinement skipped: {_pm_exc}")

            if (_s.enable_llm_node_desc or _s.enable_llm_node_assign) and _uq:
                await DagPlanBuilderV2().enrich_plan_with_llm(
                    dag_plan, _uq,
                    complexity_level=complexity_level,
                    complexity_source=_cs,
                    complexity_confidence=_cc,
                    instance_candidates=_ic,
                    enable_node_desc=_s.enable_llm_node_desc,
                    enable_node_assign=_s.enable_llm_node_assign,
                )
        except Exception as _ex:
            logger.warning(f"[Layer C] LLM node desc/assign failed, degraded to defaults: {_ex}")

        dag_span.set_attribute("node_count", len(dag_plan.nodes))
        dag_span.set_attribute("wave_count", len(dag_plan.waves))
        dag_span.add_event("dag_plan_built", {"nodes": len(dag_plan.nodes), "waves": len(dag_plan.waves)})

        try:
            await event_bus.publish(
            run_id,
            "dag_plan_built",
            {
                "plan_type": plan_type,
                "complexity_level": complexity_level,
                "complexity_confidence": plan_data.get("complexity_confidence", 0.5),
                "complexity_source": plan_data.get("complexity_source", "heuristic"),
                "total_waves": len(dag_plan.waves),
                "total_nodes": len(dag_plan.nodes),
                "verify_node": dag_plan.verify_node.node_id if dag_plan.verify_node else None,
                "primary_agent": primary_agent,
                "planner_source": getattr(dag_plan, "planner_source", None),
                "planner_reasoning": getattr(dag_plan, "planner_reasoning", None),
                "build_strategy": getattr(dag_plan, "build_strategy", None),
                "baseline_plan_id": getattr(dag_plan, "baseline_plan_id", None),
                "baseline_similarity": getattr(dag_plan, "baseline_similarity", None),
            },
                )
        except Exception:
            pass

        if ctx.is_cancelled():
            dag_span.set_attribute("cancelled_before_exec", True)
            return ""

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
            return final_output or "[FederationPlan] distributed execution completed (local fallback empty)"

        for n in dag_plan.nodes:
            await dag_state_repository.persist_node_state(run_id, n.node_id, "pending")

        async def _dag_run_handler(node: Any, inputs: dict) -> str:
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
            },
        )

        final_output = ""
        if dag_results:
            final_output = "\n\n".join(f"## {nid}\n{out}" for nid, out in dag_results.items())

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

        return final_output
    except Exception as exc:
        dag_span.record_exception(exc)
        raise
    finally:
        dag_span.end()
        tracer.end_span(dag_span)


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