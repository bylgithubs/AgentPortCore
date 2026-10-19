from agentmesh.contracts.run import RunRequest, RunResponse, RunSummary
from agentmesh.engines.langgraph_pg.infrastructure.engine_adapter import LangGraphPgEngineAdapter
from agentmesh.engines.langgraph_pg.application.deps import get_event_bus, get_run_repository
from agentmesh.engines.langgraph_pg.infrastructure.postgres.models import RunEvent
from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sse_starlette.sse import EventSourceResponse

router = APIRouter()
_adapter = LangGraphPgEngineAdapter()


@router.post("/runs", response_model=RunResponse)
async def create_run(request: RunRequest):
    try:
        return await _adapter.create_run(request)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str):
    try:
        return await _adapter.get_run(run_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/runs", response_model=list[RunSummary])
async def list_runs(thread_id: str, limit: int = 50):
    return await _adapter.list_runs(thread_id, limit)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, reason: str | None = None):
    try:
        await _adapter.cancel_run(run_id, reason)
        return {"status": "cancellation_requested", "run_id": run_id}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/runs/{run_id}/resume")
async def resume_run(run_id: str, checkpoint_id: str | None = None):
    try:
        return await _adapter.resume_run(run_id, checkpoint_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: str, resume_from_seq: int | None = None):
    event_bus = get_event_bus()

    async def generate():
        async for event in event_bus.subscribe(run_id, resume_from_seq):
            yield {"event": event.get("event_type", "event"), "data": str(event)}

    return EventSourceResponse(generate())


@router.get("/runs/{run_id}/events")
async def list_run_events(run_id: str, limit: int = 100):
    repo = get_run_repository()
    async with repo.factory() as session:
        result = await session.execute(
            select(RunEvent)
            .where(RunEvent.run_id == run_id)
            .order_by(RunEvent.seq)
            .limit(limit)
        )
        rows = result.scalars().all()
        return [
            {
                "seq": e.seq,
                "event_type": e.event_type,
                "payload": e.payload,
                "run_id": e.run_id,
                "thread_id": e.thread_id,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in rows
        ]