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


@router.post("/runs/{run_id}/resume", response_model=RunResponse)
async def resume_run(run_id: str, checkpoint_id: str | None = None):
    return await _adapter.resume_run(run_id, checkpoint_id)


@router.get("/runs/{run_id}/events")
async def get_run_events(run_id: str):
    run = await _adapter.get_run(run_id)
    history = run.execution_history or []
    events = []
    for i, msg in enumerate(history, 1):
        events.append({
            "run_id": run_id,
            "seq": i,
            "event_type": "message" if isinstance(msg, dict) and msg.get("role") else "execution_step",
            "payload": msg,
            "timestamp": msg.get("timestamp", run.created_at) if isinstance(msg, dict) else run.created_at,
        })
    if run.status == "completed":
        events.append({"run_id": run_id, "seq": len(events) + 1, "event_type": "run_completed", "payload": {}, "timestamp": run.ended_at})
    elif run.status == "cancelled":
        events.append({"run_id": run_id, "seq": len(events) + 1, "event_type": "run_cancelled", "payload": {}, "timestamp": run.ended_at})
    return events