from __future__ import annotations

from agentmesh.engines.langgraph_pg.application.deps import (
    get_event_bus,
    get_run_repository,
    get_scheduler,
)


class CancelRunUseCase:
    def __init__(self):
        self.repo = get_run_repository()
        self.scheduler = get_scheduler()
        self.event_bus = get_event_bus()

    async def execute(self, run_id: str, reason: str | None = None) -> None:
        await self.repo.mark_cancel_requested(run_id)

        await self.scheduler.cancel(run_id)

        await self.event_bus.publish(
            run_id=run_id,
            event_type="cancel_requested",
            payload={"reason": reason or "user_requested"},
        )
