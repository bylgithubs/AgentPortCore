from contextlib import asynccontextmanager

from fastapi import FastAPI, Response

from agentmesh.engines.deepagents.infrastructure.execution.runtime import get_runtime
from agentmesh.engines.deepagents.server.routers import agent, health, run


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = await get_runtime()
    await runtime.start()
    try:
        yield
    finally:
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


@app.get("/metrics")
async def metrics():
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except ImportError:
        return Response(content=b"# prometheus_client not installed\n", media_type="text/plain")