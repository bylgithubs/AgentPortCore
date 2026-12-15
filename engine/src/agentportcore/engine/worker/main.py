from __future__ import annotations

import time
from contextlib import asynccontextmanager

from agentportcore.engine import __version__
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.server.schemas import HealthResponse
from agentportcore.engine.server.startup import (
    init_agents,
    init_database,
    init_domain_services,
    init_observability,
    init_runtime,
    init_skills,
    shutdown_all,
)
from fastapi import FastAPI
from loguru import logger

START_TIME = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logger.info(
        f"starting AgentPortCore Worker v{__version__} on {settings.app_host}:{settings.app_port} (process_role=worker)"
    )
    metrics.incr("worker_startup")
    metrics.set_gauge("workers_active", 1.0)

    init_observability(settings, app)
    await init_database()
    await init_agents()
    try:
        init_skills()
    except Exception as exc:
        logger.warning(f"init_skills skipped: {exc}")
    await init_domain_services()
    await init_runtime(settings, is_worker=True)

    yield

    logger.info("shutting down AgentPortCore Worker")
    await shutdown_all()


app = FastAPI(
    title="AgentPortCore Worker",
    description=f"Background worker for Run execution, DAG scheduling, and federation (v{__version__})",
    version=__version__,
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    uptime = time.time() - START_TIME
    return HealthResponse(
        status="ok",
        version=__version__,
        uptime_seconds=uptime,
    )


@app.get("/health/live", response_model=HealthResponse)
async def health_live() -> HealthResponse:
    return HealthResponse(
        status="ok",
        version=__version__,
        uptime_seconds=time.time() - START_TIME,
    )


@app.get("/health/ready")
async def health_ready():
    from fastapi.responses import JSONResponse

    db_ok = True
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from sqlalchemy import text
        async with db_manager.session() as db:
            await db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    ready = db_ok
    payload = HealthResponse(
        status="ok" if ready else "degraded",
        version=__version__,
        uptime_seconds=time.time() - START_TIME,
    )
    if not ready:
        from agentportcore.engine.infrastructure.observability.alert_service import (
            AlertCategory,
            AlertSeverity,
            fire_and_forget_alert,
        )

        fire_and_forget_alert(
            title="Worker readiness degraded",
            message="PostgreSQL unavailable",
            category=AlertCategory.PG_UNAVAILABLE,
            severity=AlertSeverity.CRITICAL,
            extra={"uptime_seconds": int(time.time() - START_TIME)},
        )
        return JSONResponse(status_code=503, content=payload.model_dump())
    return payload


@app.get("/v1/metrics/prometheus")
async def worker_metrics_prometheus():
    from agentportcore.engine.infrastructure.observability.metrics_prometheus import render_all
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(content=render_all(metrics), media_type="text/plain; version=0.0.4")


@app.get("/v1/metrics")
async def worker_metrics_json():
    from fastapi.responses import JSONResponse

    return JSONResponse(content=metrics.snapshot())


if __name__ == "__main__":
    from pathlib import Path

    import uvicorn

    _pkg_root = str(Path(__file__).resolve().parent.parent)
    uvicorn.run(
        "agentportcore.engine.worker.main:app",
        host="0.0.0.0",
        port=5051,
        reload=True,
        reload_dirs=[_pkg_root],
    )