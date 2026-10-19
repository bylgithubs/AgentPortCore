from fastapi import APIRouter

from agentmesh.contracts.run import RunRequest, RunResponse, RunSummary

from agentmesh.engines.deepagents.infrastructure.engine_adapter import DeepAgentsAdapter

router = APIRouter()
_adapter = DeepAgentsAdapter()


@router.post("/runs", response_model=RunResponse)
async def create_run(request: RunRequest):
    return await _adapter.create_run(request)


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str):
    return await _adapter.get_run(run_id)


@router.get("/runs", response_model=list[RunSummary])
async def list_runs(thread_id: str, limit: int = 50):
    return await _adapter.list_runs(thread_id, limit)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, reason: str | None = None):
    await _adapter.cancel_run(run_id, reason)
    return {"status": "cancellation_requested", "run_id": run_id}