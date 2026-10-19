from contextlib import asynccontextmanager

from agentmesh.engines.langgraph_pg.application.deps import init_deps, reset_deps
from agentmesh.engines.langgraph_pg.server.routers import agent, health, run
from fastapi import FastAPI, Response


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_deps()
    try:
        yield
    finally:
        await reset_deps()


app = FastAPI(
    title="AgentMesh LangGraph PG Engine API",
    description="Control Plane for AgentMesh LangGraph PostgreSQL Engine",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(run.router, prefix="/api/v1", tags=["runs"])
app.include_router(agent.router, prefix="/api/v1", tags=["agents"])
app.include_router(health.router, prefix="", tags=["health"])


@app.get("/metrics")
async def metrics():
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        data = generate_latest()
        return Response(content=data, media_type=CONTENT_TYPE_LATEST)
    except ImportError:
        return Response(content=b"# prometheus_client not installed\n", media_type="text/plain")