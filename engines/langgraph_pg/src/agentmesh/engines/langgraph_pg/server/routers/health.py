import sqlalchemy as sa
from agentmesh.engines.langgraph_pg.application.deps import get_run_repository, get_scheduler
from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health():
    from agentmesh.shared.config.settings import get_settings
    from agentmesh.shared.database import get_async_engine

    get_settings()
    scheduler = get_scheduler()

    db_ok = True
    try:
        engine = get_async_engine()
        async with engine.connect() as conn:
            await conn.execute(sa.text("SELECT 1"))
    except Exception:
        db_ok = False

    queued = 0
    running = 0
    try:
        repo = get_run_repository()
        queued = await repo.count_by_status("queued")
        running = await repo.count_by_status("running")
    except Exception:  # noqa: S110
        pass

    return {
        "status": "ok",
        "service": "agentmesh-engine-langgraph-pg",
        "version": "0.1.0",
        "engine_slug": "langgraph_pg",
        "scheduler_running": scheduler.is_running,
        "active_workers": 0,
        "queued_runs": queued,
        "active_runs": running,
        "db_ok": db_ok,
    }
