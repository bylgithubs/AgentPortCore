from contextlib import asynccontextmanager

from agentmesh.apps.product_a.engine_client.http_client import get_engine_client
from agentmesh.contracts.run import RunRequest
from fastapi import FastAPI


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="AgentMesh Product A",
    description="Layer4 示例产品：通过 contracts.EnginePort 调用 LangGraph PG 引擎",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    client = get_engine_client()
    engine_health = await client.health()
    return {
        "status": "ok",
        "service": "agentmesh-product-a",
        "version": "0.1.0",
        "engine_health": engine_health.model_dump(),
    }


@app.post("/api/v1/chat")
async def chat(request: RunRequest):
    client = get_engine_client()
    return await client.create_run(request)


@app.get("/api/v1/runs/{run_id}")
async def get_run(run_id: str):
    client = get_engine_client()
    return await client.get_run(run_id)


@app.get("/api/v1/runs")
async def list_runs(thread_id: str, limit: int = 50):
    client = get_engine_client()
    return await client.list_runs(thread_id, limit)
