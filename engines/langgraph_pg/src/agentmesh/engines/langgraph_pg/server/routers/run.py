from agentmesh.contracts.run import RunRequest, RunResponse, RunSummary
from agentmesh.engines.langgraph_pg.application.deps import get_event_bus, get_run_repository
from agentmesh.engines.langgraph_pg.application.use_cases.cancel_run import CancelRunUseCase
from agentmesh.engines.langgraph_pg.application.use_cases.create_run import CreateRunUseCase
from agentmesh.engines.langgraph_pg.infrastructure.postgres.models import RunEvent
from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sse_starlette.sse import EventSourceResponse

router = APIRouter()


@router.post("/runs", response_model=RunResponse)
async def create_run(request: RunRequest):
    try:
        use_case = CreateRunUseCase()
        result = await use_case.execute(request)
        return RunResponse(**result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str):
    repo = get_run_repository()
    run = await repo.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return RunResponse(**run)


@router.get("/runs", response_model=list[RunSummary])
async def list_runs(thread_id: str, limit: int = 50):
    repo = get_run_repository()
    runs = await repo.list_runs_by_thread(thread_id, limit)
    return [
        RunSummary(
            id=r["id"],
            conversation_thread_id=r["conversation_thread_id"],
            agent_slug=r["agent_slug"],
            status=r["status"],
            attempt_count=r.get("attempt_count", 0),
            created_at=r.get("created_at", ""),
        )
        for r in runs
    ]


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, reason: str | None = None):
    use_case = CancelRunUseCase()
    await use_case.execute(run_id, reason)
    return {"status": "cancellation_requested", "run_id": run_id}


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
