from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any

from agentmesh.engines.langgraph_pg.agents.chatbot.manifest import BUILTIN_AGENTS
from agentmesh.engines.langgraph_pg.application.deps import (
    get_agent_registry,
    get_checkpoint_store,
    get_event_bus,
    get_execution_runtime,
    get_lease_manager,
    get_run_repository,
    get_security_gateway,
)
from agentmesh.engines.langgraph_pg.domain.entities.run import (
    NonRetryableRunError,
    RetryableRunError,
    RuntimeCleanupPendingError,
)
from agentmesh.engines.langgraph_pg.infrastructure.execution.graph_builder import ManifestGraphBuilder
from agentmesh.engines.langgraph_pg.infrastructure.observability import prometheus_metrics as pm
from agentmesh.shared.config.settings import get_settings
from agentmesh.shared.observability.tracer import start_span
from loguru import logger

if TYPE_CHECKING:
    from agentmesh.engines.langgraph_pg.domain.value_objects.run_context import RunContext


class RunExecutor:
    """主执行流程（11 步）。由 Worker scheduler 调用。"""

    def __init__(self):
        self.settings = get_settings()
        self.repo = get_run_repository()
        self.lease_manager = get_lease_manager()
        self.event_bus = get_event_bus()
        self.runtime = get_execution_runtime()
        self.security_gateway = get_security_gateway()
        self.agent_registry = get_agent_registry()
        self.checkpoint_store = get_checkpoint_store()
        self.graph_builder = ManifestGraphBuilder()

    async def execute(self, run_id: str) -> None:
        worker_id = self.settings.WORKER_ID
        run_context = await self.lease_manager.create_run_context(run_id)

        run = await self.repo.get_run(run_id)
        if not run:
            logger.error(f"Run not found: {run_id}")
            return

        with start_span(
            "run_executor.execute",
            attributes={
                "run_id": run_id,
                "agent_slug": run["agent_slug"],
                "worker_id": worker_id,
                "thread_id": run["conversation_thread_id"],
            },
        ):
            try:
                await self._execute_inner(run_id, run_context, worker_id, run)
            except RuntimeCleanupPendingError as e:
                logger.warning(f"Runtime cleanup pending for {run_id}: {e}")
                await self._handle_cleanup_pending(run_id, run_context)
            except RetryableRunError as e:
                logger.warning(f"Retryable error for {run_id}: {e}")
                await self._handle_retry(run_id, str(e))
            except NonRetryableRunError as e:
                logger.error(f"Non-retryable error for {run_id}: {e}")
                await self._fail_run(run_id, "NonRetryableError", str(e))
            except Exception as e:
                logger.error(f"Unexpected error for {run_id}: {e}")
                await self._handle_error(run_id, e)

    async def _execute_inner(self, run_id: str, run_context: RunContext, worker_id: str, run: dict) -> None:
        with start_span("run_executor.acquire_lease", attributes={"run_id": run_id}):
            acquired = await self.lease_manager.acquire_lease(run_id, worker_id)
            if not acquired:
                logger.debug(f"Lease not acquired for {run_id}, skipping")
                return

        with start_span("run_executor.mark_running", attributes={"run_id": run_id}):
            await self.repo.mark_running(run_id, worker_id)
            run_context = await self.lease_manager.create_run_context(run_id)
            pm.emit_created(agent_slug=run["agent_slug"])

        with start_span(
            "run_executor.security_gate",
            attributes={"run_id": run_id, "uid": run["uid"]},
        ):
            try:
                passed = await self.security_gateway.verify_four_layer_gate(
                    uid=run["uid"],
                    project_id=run.get("project_id"),
                    thread_id=run["conversation_thread_id"],
                    run_id=run_id,
                )
                if not passed:
                    await self._fail_run(run_id, "SecurityGateFailed", "Four-layer security gate verification failed")
                    return
            except Exception as e:
                await self._fail_run(run_id, "SecurityGateError", str(e))
                return

        heartbeat_task = asyncio.create_task(self._heartbeat_loop(run_id, worker_id, run_context))

        await self.event_bus.publish(
            run_id=run_id,
            event_type="run_started",
            payload={"worker_id": worker_id},
            thread_id=run["conversation_thread_id"],
        )

        try:
            with start_span(
                "run_executor.execute_graph",
                attributes={"run_id": run_id, "agent_slug": run["agent_slug"]},
            ), pm.track_run_duration(agent_slug=run["agent_slug"]):
                try:
                    result = await asyncio.wait_for(
                        self._execute_with_cancel(run_id, run, run_context),
                        timeout=3600,
                    )
                except TimeoutError:
                    raise RetryableRunError("Run exceeded timeout of 3600s") from None
                except asyncio.CancelledError:
                    raise RuntimeCleanupPendingError("Run was cancelled") from None
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task

        if run_context.is_lease_lost:
            logger.warning(f"Lease lost during execution for {run_id}")
            return

        if run_context.is_cancelled:
            await self.repo.mark_terminal(run_id, "cancelled")
            await self.event_bus.publish(
                run_id=run_id, event_type="run_cancelled", thread_id=run["conversation_thread_id"]
            )
            pm.emit_cancelled(agent_slug=run["agent_slug"])
            return

        messages = result.get("messages", []) if isinstance(result, dict) else []
        history = []
        for msg in messages:
            if hasattr(msg, "type") and hasattr(msg, "content"):
                history.append({"role": msg.type, "content": msg.content})
            elif isinstance(msg, dict):
                history.append(msg)

        if history:
            await self.repo.update_execution_history(run_id, history)

        await self.repo.mark_terminal(run_id, "completed")
        await self.event_bus.publish(
            run_id=run_id,
            event_type="run_completed",
            payload=result if isinstance(result, dict) else {"result": str(result)},
            thread_id=run["conversation_thread_id"],
        )
        pm.emit_completed(agent_slug=run["agent_slug"])

    async def _heartbeat_loop(self, run_id: str, worker_id: str, ctx: RunContext) -> None:
        interval = self.settings.HEARTBEAT_INTERVAL_SECONDS
        while not ctx.is_lease_lost:
            try:
                await asyncio.sleep(interval)
                renewed = await self.lease_manager.renew_lease(run_id, worker_id)
                if not renewed:
                    ctx.mark_lease_lost()
                    logger.warning(f"Lease renewal failed for {run_id}")
                    return
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.error(f"Heartbeat error for {run_id}: {e}")

    async def _resolve_manifest(self, agent_slug: str) -> dict[str, Any] | None:
        builtin = BUILTIN_AGENTS.get(agent_slug)
        db_manifest = await self.agent_registry.get(agent_slug)
        if db_manifest is None:
            return builtin
        if builtin is None:
            return db_manifest
        merged = {**builtin, **db_manifest}
        if "nodes" not in merged or not merged["nodes"]:
            merged["nodes"] = builtin.get("nodes", [])
        if "edges" not in merged or not merged["edges"]:
            merged["edges"] = builtin.get("edges", [])
        return merged

    async def _execute_with_cancel(self, run_id: str, run: dict, ctx: RunContext) -> Any:
        agent_slug = run["agent_slug"]
        manifest = await self._resolve_manifest(agent_slug)
        if not manifest:
            raise NonRetryableRunError(f"Agent manifest not found: {agent_slug}")

        graph = self.graph_builder.build(manifest)
        thread_id = run["conversation_thread_id"]

        checkpoint = None
        if self.checkpoint_store is not None:
            checkpoint = await self.checkpoint_store.load(thread_id)

        async def monitor_cancel():
            while not ctx.is_cancelled:
                await asyncio.sleep(0.5)
                latest = await self.repo.get_run(run_id)
                if latest and latest.get("cancel_requested"):
                    ctx.request_cancel()
                    return

        monitor_task = asyncio.create_task(monitor_cancel())

        try:
            input_payload = run.get("input_payload", {})
            initial_state = {
                "user_input": input_payload.get("message", ""),
                "messages": input_payload.get("messages", []),
            }
            result = await self.runtime.execute(
                graph=graph,
                initial_state=initial_state,
                thread_id=thread_id,
                checkpoint=checkpoint,
            )

            if ctx.is_cancelled:
                raise RuntimeCleanupPendingError("Run was cancelled mid-execution")

            return result
        finally:
            monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await monitor_task

    async def _handle_retry(self, run_id: str, error_msg: str) -> None:
        await self._release_and_mark(run_id, is_retryable=True)
        await self.event_bus.publish(
            run_id=run_id,
            event_type="run_retrying",
            payload={"error": error_msg},
        )
        run = await self.repo.get_run(run_id)
        if run:
            pm.emit_retrying(agent_slug=run["agent_slug"])

    async def _handle_cleanup_pending(self, run_id: str, ctx: RunContext) -> None:
        await self._release_and_mark(run_id, is_retryable=True)

    async def _handle_error(self, run_id: str, exc: Exception) -> None:
        from agentmesh.engines.langgraph_pg.domain.entities.run import RetryStrategy

        run = await self.repo.get_run(run_id)
        if not run:
            return

        strategy = RetryStrategy(max_retries=run.get("max_retries", 2))
        should_retry = strategy.should_retry(
            type("Entity", (), {"attempt_count": run.get("attempt_count", 0)})(), exc
        )

        if should_retry:
            await self._handle_retry(run_id, str(exc))
        else:
            await self._fail_run(run_id, exc.__class__.__name__, str(exc))

    async def _fail_run(self, run_id: str, error_type: str, error_message: str) -> None:
        await self.repo.mark_terminal(run_id, "failed", error_type=error_type, error_message=error_message)
        await self.event_bus.publish(
            run_id=run_id,
            event_type="run_failed",
            payload={"error_type": error_type, "error_message": error_message},
        )
        run = await self.repo.get_run(run_id)
        if run:
            pm.emit_failed(agent_slug=run["agent_slug"], error_type=error_type)

    async def _release_and_mark(self, run_id: str, is_retryable: bool) -> None:
        await self.lease_manager.release_lease(run_id, self.settings.WORKER_ID)
        if not is_retryable:
            await self.repo.mark_terminal(run_id, "failed")