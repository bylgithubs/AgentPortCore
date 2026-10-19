from contextlib import asynccontextmanager

from agentmesh.engines.langgraph_pg.application.deps import (
    get_run_repository,
    get_scheduler,
    init_deps,
    reset_deps,
)
from agentmesh.engines.langgraph_pg.application.use_cases.reconcile import ReconcileUseCase
from agentmesh.engines.langgraph_pg.application.use_cases.run_executor import RunExecutor
from agentmesh.shared.config.settings import get_settings
from fastapi import FastAPI
from loguru import logger

_reconcile_task = None
_scheduler_loop_task = None


async def _scheduler_dispatch_loop():
    """持续从 scheduler 队列中取出 Run 并执行（Data Plane 主循环）。"""
    import asyncio

    executor = RunExecutor()
    scheduler = get_scheduler()

    logger.info("[Worker] scheduler dispatch loop started")
    try:
        while True:
            run_id = await scheduler.pop_next_run()
            if run_id is None:
                await asyncio.sleep(0.1)
                continue
            logger.info(f"[Worker] dispatching run: {run_id}")
            try:
                await executor.execute(run_id)
            except Exception as e:
                logger.exception(f"[Worker] run_executor crashed for {run_id}: {e}")
    except asyncio.CancelledError:
        logger.info("[Worker] scheduler dispatch loop cancelled")


async def _reconcile_loop():
    """后台 Reconciler：定期抢占卡死的 Run。"""
    import asyncio

    s = get_settings()
    reconcile = ReconcileUseCase()

    logger.info(f"[Worker] reconcile loop started (interval={s.RECONCILE_INTERVAL_SECONDS}s)")
    try:
        while True:
            try:
                await reconcile.reconcile_once()
            except Exception as e:
                logger.exception(f"[Worker] reconcile iteration failed: {e}")
            await asyncio.sleep(s.RECONCILE_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        logger.info("[Worker] reconcile loop cancelled")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _reconcile_task, _scheduler_loop_task
    import asyncio

    await init_deps()

    get_scheduler()
    s = get_settings()

    if s.PROCESS_ROLE == "worker":
        _scheduler_loop_task = asyncio.create_task(_scheduler_dispatch_loop())
        _reconcile_task = asyncio.create_task(_reconcile_loop())

    try:
        yield
    finally:
        if _scheduler_loop_task and not _scheduler_loop_task.done():
            _scheduler_loop_task.cancel()
        if _reconcile_task and not _reconcile_task.done():
            _reconcile_task.cancel()
        await reset_deps()


app = FastAPI(
    title="AgentMesh LangGraph PG Engine Worker",
    description="Data Plane: scheduler dispatch loop + CAS lease + Run executor + Reconciler",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    scheduler = get_scheduler()
    repo = get_run_repository()

    db_ok = True
    try:
        import sqlalchemy as sa
        from agentmesh.shared.database import get_async_engine

        engine = get_async_engine()
        async with engine.connect() as conn:
            await conn.execute(sa.text("SELECT 1"))
    except Exception:
        db_ok = False

    queued = 0
    running = 0
    try:
        queued = await repo.count_by_status("queued")
        running = await repo.count_by_status("running")
    except Exception:  # noqa: S110
        pass

    return {
        "status": "ok",
        "service": "agentmesh-engine-lg-pg-worker",
        "version": "0.1.0",
        "scheduler_running": scheduler.is_running,
        "active_workers": 1,
        "queued_runs": queued,
        "active_runs": running,
        "db_ok": db_ok,
    }


@app.get("/metrics")
async def metrics():
    try:
        from fastapi import Response
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        data = generate_latest()
        return Response(content=data, media_type=CONTENT_TYPE_LATEST)
    except ImportError:
        return {"metrics_available": False}
