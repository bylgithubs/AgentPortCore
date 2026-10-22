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

            if plan_type and plan_type in ("plan_execute", "full_orchestration", "sequential"):
                final_output = await _execute_dag_plan(
                    run=run,
                    run_id=run_id,
                    plan_type=plan_type,
                    agent_context=agent_context,
                    ctx=ctx,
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
        dag_plan = build_plan_from_query(
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            sub_agents=sub_agents,
            need_verify=need_verify,
        )

        dag_span.set_attribute("node_count", len(dag_plan.nodes))
        dag_span.set_attribute("wave_count", len(dag_plan.waves))
        dag_span.add_event("dag_plan_built", {"nodes": len(dag_plan.nodes), "waves": len(dag_plan.waves)})

        if ctx.is_cancelled():
            dag_span.set_attribute("cancelled_before_exec", True)
            return ""

        await event_bus.publish(
            run_id,
            "dag_plan",
            {
                "plan_type": plan_type,
                "nodes": [{"node_id": n.node_id, "agent_slug": n.agent_slug} for n in dag_plan.nodes],
                "waves": dag_plan.waves,
                "verify": dag_plan.verify_node is not None,
            },
        )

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
            agent_context=agent_context,
        )

        final_output = ""
        if dag_results:
            final_output = "\n\n".join(f"## {nid}\n{out}" for nid, out in dag_results.items())

        if dag_plan.verify_node and dag_plan.verify_node.status == "completed":
            verify_result = dag_plan.verify_node.result or {}
            await event_bus.publish(run_id, "verify_result", verify_result)

        dag_span.set_attribute("completed_node_count", len(dag_results or {}))
        return final_output
    except Exception as exc:
        dag_span.record_exception(exc)
        raise
    finally:
        dag_span.end()
        tracer.end_span(dag_span)
