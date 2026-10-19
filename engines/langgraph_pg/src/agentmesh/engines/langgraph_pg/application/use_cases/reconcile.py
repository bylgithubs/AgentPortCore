from __future__ import annotations

from agentmesh.engines.langgraph_pg.application.deps import (
    get_event_bus,
    get_lease_manager,
    get_run_repository,
)
from agentmesh.shared.config.settings import get_settings


class ReconcileUseCase:
    """后台收敛：扫描过期 lease 的 Run → 标记重新 queued 或 failed。"""

    def __init__(self):
        self.repo = get_run_repository()
        self.lease_manager = get_lease_manager()
        self.event_bus = get_event_bus()
        self.settings = get_settings()

    async def reconcile_once(self) -> int:
        expired = await self.repo.list_expired_leases(limit=100)
        reconciled = 0

        for run in expired:
            run_id = run["id"]
            attempt_count = run.get("attempt_count", 0)
            max_retries = run.get("max_retries", 2)

            if attempt_count < max_retries:
                await self.repo.mark_queued(run_id)
                await self.event_bus.publish(
                    run_id=run_id,
                    event_type="run_requeued",
                    payload={"reason": "lease_expired", "attempt": attempt_count + 1},
                    thread_id=run.get("conversation_thread_id"),
                )
            else:
                await self.repo.mark_terminal(
                    run_id=run_id,
                    status="failed",
                    error_type="WorkerCrash",
                    error_message=f"Worker lease expired after {attempt_count} attempts",
                )
                await self.event_bus.publish(
                    run_id=run_id,
                    event_type="run_failed",
                    payload={"error_type": "WorkerCrash", "attempts": attempt_count},
                    thread_id=run.get("conversation_thread_id"),
                )

            reconciled += 1

        return reconciled
