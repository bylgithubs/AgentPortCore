from fastapi import FastAPI, Response

from agentmesh.engines.deepagents.server.routers import agent, health, run

app = FastAPI(
    title="AgentMesh DeepAgents Engine API",
    description="Lightweight LangChain-based Engine for AgentMesh",
    version="0.1.0",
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