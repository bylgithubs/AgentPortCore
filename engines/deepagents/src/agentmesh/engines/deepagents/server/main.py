import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from loguru import logger

from agentmesh.engines.deepagents.infrastructure.execution.runtime import get_runtime
from agentmesh.engines.deepagents.server.routers import agent, health, run


def _start_agent_watcher() -> threading.Thread | None:
    try:
        from scripts.watch_reload_agents import main as watch_main

        t = threading.Thread(target=watch_main, daemon=True, name="agent-watcher")
        t.start()
        logger.info("[DeepAgents] Agent manifest watcher thread started (watchdog)")
        return t
    except ImportError:
        logger.info("[DeepAgents] watchdog not installed, agent hot-reload disabled. pip install watchdog to enable.")
        return None
    except Exception as e:
        logger.warning(f"[DeepAgents] Agent watcher failed to start: {e}")
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = await get_runtime()
    await runtime.start()

    watcher_thread = _start_agent_watcher()

    try:
        yield
    finally:
        if watcher_thread is not None:
            logger.info("[DeepAgents] Agent watcher thread will exit on process shutdown")
        await runtime.stop()


app = FastAPI(
    title="AgentMesh DeepAgents Engine API",
    description="Lightweight LangChain-based Engine for AgentMesh",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(run.router, prefix="/api/v1", tags=["runs"])
app.include_router(agent.router, prefix="/api/v1", tags=["agents"])
app.include_router(health.router, prefix="", tags=["health"])

try:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    logger.info("[DeepAgents] OTel FastAPI instrumentation enabled")
except ImportError:
    pass


@app.get("/metrics")
async def metrics():
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except ImportError:
        return Response(content=b"# prometheus_client not installed\n", media_type="text/plain")