from contextlib import asynccontextmanager

from agentportcore.apps.product_a.engine_client.http_client import get_engine_client
from agentportcore.contracts.run import RunRequest
from fastapi import FastAPI, HTTPException


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="AgentPortCore Product A",
    description="Layer4 产品：通过 contracts.EnginePort + engine_slug 路由调用多引擎",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    client = get_engine_client()
    engines = client.list_engines()
    engine_health = None
    for _e in engines:
        try:
            eng_health = await client.health()
            engine_health = eng_health.model_dump()
            break
        except Exception:
            continue
    return {
        "status": "ok",
        "service": "agentportcore-product-a",
        "version": "0.1.0",
        "available_engines": engines,
        "engine_health": engine_health,
    }


@app.get("/api/v1/engines")
async def list_engines():
    client = get_engine_client()
    return {"engines": client.list_engines()}


@app.post("/api/v1/chat")
async def chat(request: RunRequest):
    client = get_engine_client()
    try:
        return await client.create_run(request)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/v1/runs/{run_id}")
async def get_run(run_id: str):
    client = get_engine_client()
    return await client.get_run(run_id)


@app.get("/api/v1/runs")
async def list_runs(thread_id: str, limit: int = 50):
    client = get_engine_client()
    return await client.list_runs(thread_id, limit)


if __name__ == "__main__":
    from pathlib import Path

    import uvicorn

    _pkg_root = str(Path(__file__).resolve().parent.parent)
    uvicorn.run(
        "agentportcore.apps.product_a.server.main:app",
        host="0.0.0.0",
        port=5060,
        reload=True,
        reload_dirs=[_pkg_root],
    )