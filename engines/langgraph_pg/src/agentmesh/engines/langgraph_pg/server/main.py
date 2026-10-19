from contextlib import asynccontextmanager

from agentmesh.engines.langgraph_pg.application.deps import init_deps, reset_deps
from agentmesh.engines.langgraph_pg.infrastructure.asyncio_scheduler.worker import WorkerDispatchLoop
from agentmesh.engines.langgraph_pg.server.routers import agent, health, run
from fastapi import FastAPI, Response
from loguru import logger

_worker_loop: WorkerDispatchLoop | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker_loop
    await init_deps()

    _worker_loop = WorkerDispatchLoop(poll_interval=0.5)
    await _worker_loop.start()
    logger.info("[LangGraph PG] WorkerDispatchLoop started")

    try:
        yield
    finally:
        if _worker_loop is not None:
            await _worker_loop.stop()
            _worker_loop = None
        await reset_deps()
        logger.info("[LangGraph PG] WorkerDispatchLoop stopped, deps reset")


app = FastAPI(
    title="AgentMesh LangGraph PG Engine API",
    description="Control Plane for AgentMesh LangGraph PostgreSQL Engine",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(run.router, prefix="/api/v1", tags=["runs"])
app.include_router(agent.router, prefix="/api/v1", tags=["agents"])
app.include_router(health.router, prefix="", tags=["health"])

try:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    logger.info("[LangGraph PG] OTel FastAPI instrumentation enabled")
except ImportError:
    pass


@app.get("/metrics")
async def metrics():
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        data = generate_latest()
        return Response(content=data, media_type=CONTENT_TYPE_LATEST)
    except ImportError:
        return Response(content=b"# prometheus_client not installed\n", media_type="text/plain")