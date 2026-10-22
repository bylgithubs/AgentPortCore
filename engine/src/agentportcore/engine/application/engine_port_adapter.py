from __future__ import annotations

from typing import TYPE_CHECKING

from agentportcore.contracts.engine import EnginePort
from agentportcore.contracts.exceptions import RunNotFoundError
from agentportcore.contracts.run import (
    EngineHealth,
    RunRequest,
    RunResponse,
    RunStatus,
    RunSummary,
)
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from agentportcore.contracts.event import StreamEvent


class EnginePortAdapter(EnginePort):
    def __init__(self, engine_slug: str = "agentportcore"):
        self._engine_slug = engine_slug

    async def create_run(self, request: RunRequest) -> RunResponse:
        from agentportcore.engine.application.use_cases.run_service import create_chat_run

        message = request.input.get("message", "") if isinstance(request.input, dict) else str(request.input)
        result = await create_chat_run(
            uid=request.uid,
            agent_slug=request.agent_slug,
            message=message,
            thread_id=request.conversation_thread_id,
            project_id=request.project_id,
        )
        return RunResponse(
            id=result.run_id,
            conversation_thread_id=result.thread_id or request.conversation_thread_id,
            uid=request.uid,
            agent_slug=request.agent_slug,
            status=RunStatus.RUNNING,
            created_at="",
        )

    async def get_run(self, run_id: str) -> RunResponse:
        from agentportcore.engine.application.use_cases.run_service import get_run

        data = await get_run(run_id)
        if data is None:
            raise RunNotFoundError(run_id)
        return RunResponse(
            id=data.get("id", run_id),
            conversation_thread_id=data.get("conversation_thread_id", ""),
            uid=data.get("uid", ""),
            agent_slug=data.get("agent_slug", ""),
            status=RunStatus(data.get("status", "queued")),
            created_at=data.get("created_at", ""),
        )

    async def cancel_run(self, run_id: str, reason: str | None = None) -> None:
        from agentportcore.engine.application.use_cases.run_service import cancel_run

        ok = await cancel_run(run_id)
        if not ok:
            logger.warning(f"EnginePortAdapter: cancel_run returned false for run={run_id}")

    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> RunResponse:
        from agentportcore.engine.application.use_cases.resume_run import resume_run_execution

        data = await resume_run_execution(run_id=run_id, checkpoint_id=checkpoint_id)
        return RunResponse(
            id=data.get("id", run_id) if isinstance(data, dict) else run_id,
            conversation_thread_id=data.get("conversation_thread_id", "") if isinstance(data, dict) else "",
            uid="",
            agent_slug="",
            status=RunStatus.INTERRUPTED,
            created_at="",
        )

    async def list_runs(self, thread_id: str, limit: int = 50) -> list[RunSummary]:
        from agentportcore.engine.application.use_cases.run_service import list_runs_by_thread

        raw = await list_runs_by_thread(thread_id)
        runs = raw[:limit]
        return [
            RunSummary(
                id=r.get("id", ""),
                conversation_thread_id=r.get("conversation_thread_id", thread_id),
                agent_slug=r.get("agent_slug", ""),
                status=RunStatus(r.get("status", "queued")),
                attempt_count=r.get("attempt_count", 0),
                created_at=r.get("created_at", ""),
            )
            for r in runs
        ]

    def stream_run(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[StreamEvent]:
        from agentportcore.engine.application.use_cases.agent_stream import stream_agent_with_cancel

        return stream_agent_with_cancel(run_id=run_id)

    async def health(self) -> EngineHealth:
        return EngineHealth(
            engine_slug=self._engine_slug,
            status="ok",
            scheduler_running=True,
            active_workers=0,
            queued_runs=0,
            active_runs=0,
            db_ok=True,
        )
