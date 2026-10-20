from __future__ import annotations

import time
from contextlib import asynccontextmanager

from agentmesh.engine import __version__
from agentmesh.engine.config.settings import get_settings
from agentmesh.engine.infrastructure.observability.metrics import metrics
from agentmesh.engine.server.schemas import HealthResponse
from agentmesh.engine.server.startup import (
    init_agents,
    init_database,
    init_domain_services,
    init_observability,
    init_runtime,
    shutdown_all,
)
from fastapi import FastAPI
from loguru import logger

START_TIME = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI) -> None:
    settings = get_settings()
    logger.info(
        f"starting AgentMesh Worker v{__version__} on {settings.app_host}:{settings.app_port} (process_role=worker)"
    )
    metrics.incr("worker_startup")

    init_observability(settings)
    await init_database()
    await init_agents()
    await init_domain_services()
    await init_runtime(settings, is_worker=True)

    yield

    logger.info("shutting down AgentMesh Worker")
    await shutdown_all()


app = FastAPI(
    title="AgentMesh Worker",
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
