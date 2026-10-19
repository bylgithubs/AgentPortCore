from agentmesh.contracts.engine import EnginePort
from agentmesh.contracts.event import StreamEvent
from agentmesh.contracts.run import EngineHealth, RunRequest, RunResponse, RunSummary

from agentmesh.engines.langgraph_pg.application.deps import (
    get_event_bus,
    get_run_repository,
    get_scheduler,
)
from agentmesh.engines.langgraph_pg.application.use_cases.cancel_run import CancelRunUseCase
from agentmesh.engines.langgraph_pg.application.use_cases.create_run import CreateRunUseCase


class LangGraphPgEngineAdapter(EnginePort):
    """LangGraph + Postgres 引擎的 EnginePort 实现。

    Layer4 产品域通过 contracts.EnginePort 调用引擎，
    此适配器将调用委托给 use_cases + repository。
    """

    engine_slug: str = "langgraph_pg"

    async def create_run(self, request: RunRequest) -> RunResponse:
        use_case = CreateRunUseCase()
        result = await use_case.execute(request)
        return RunResponse(**result)

    async def get_run(self, run_id: str) -> RunResponse:
        repo = get_run_repository()
        run = await repo.get_run(run_id)
        if not run:
            raise ValueError(f"Run not found: {run_id}")
        return RunResponse(**run)

    async def cancel_run(self, run_id: str, reason: str | None = None) -> None:
        use_case = CancelRunUseCase()
        await use_case.execute(run_id, reason)

    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> RunResponse:
        repo = get_run_repository()
        await repo.mark_queued(run_id)
        await get_scheduler().submit_run(run_id)
        run = await repo.get_run(run_id)
        if not run:
            raise ValueError(f"Run not found: {run_id}")
        return RunResponse(**run)

    async def list_runs(self, thread_id: str, limit: int = 50) -> list[RunSummary]:
        repo = get_run_repository()
        runs = await repo.list_runs_by_thread(thread_id, limit)
        return [
            RunSummary(
                id=r["id"],
                conversation_thread_id=r["conversation_thread_id"],
                agent_slug=r["agent_slug"],
                status=r["status"],
                attempt_count=r.get("attempt_count", 0),
                created_at=r.get("created_at", ""),
            )
            for r in runs
        ]

    def stream_run(self, run_id: str, resume_from_seq: int | None = None):
        event_bus = get_event_bus()

        async def _stream():
            async for event in event_bus.subscribe(run_id, resume_from_seq):
                yield StreamEvent(
                    event_type=event.get("event_type", "event"),
                    payload=event.get("payload", {}),
                    run_id=event["run_id"],
                    thread_id=event.get("thread_id"),
                    seq=event.get("seq", 0),
                )

        return _stream()

    async def health(self) -> EngineHealth:
        import sqlalchemy as sa
        from agentmesh.shared.database import get_async_engine

        scheduler = get_scheduler()
        repo = get_run_repository()

        db_ok = True
        try:
            engine = get_async_engine()
            async with engine.connect() as conn:
                await conn.execute(sa.text("SELECT 1"))
        except Exception:
            db_ok = False

        queued = running = 0
        try:
            queued = await repo.count_by_status("queued")
            running = await repo.count_by_status("running")
        except Exception:
            pass

        return EngineHealth(
            engine_slug=self.engine_slug,
            status="ok",
            scheduler_running=scheduler.is_running,
            active_workers=0,
            queued_runs=queued,
            active_runs=running,
            db_ok=db_ok,
        )