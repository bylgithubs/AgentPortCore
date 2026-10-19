from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from agentmesh.contracts.engine import EnginePort
from agentmesh.contracts.event import StreamEvent
from agentmesh.contracts.run import EngineHealth, RunRequest, RunResponse, RunSummary
from loguru import logger

from agentmesh.engines.deepagents.agents.simple.manifest import BUILTIN_AGENTS, get_agent_manifest
from agentmesh.engines.deepagents.config.settings import get_deepagents_settings
from agentmesh.engines.deepagents.infrastructure import observability as obs

_in_memory_runs: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DeepAgentsAdapter(EnginePort):
    """DeepAgents 引擎的 EnginePort 实现。

    轻量级运行时：LangChain LLM 直接调用，内存存储 Run 状态，
    适合快速开发 / 轻量场景 / 边缘部署。
    """

    engine_slug: str = "deepagents"

    async def create_run(self, request: RunRequest) -> RunResponse:
        run_id = uuid.uuid4().hex
        created = _now_iso()

        obs.da_run_created.labels(agent_slug=request.agent_slug).inc()

        run = {
            "id": run_id,
            "conversation_thread_id": request.conversation_thread_id,
            "uid": request.uid,
            "agent_slug": request.agent_slug,
            "status": "queued",
            "attempt_count": 1,
            "max_retries": request.max_retries or 2,
            "owner_worker_id": None,
            "cancel_requested": False,
            "checkpoint_thread_id": None,
            "input_payload": request.input or {},
            "execution_history": [],
            "token_usage": {},
            "error_type": None,
            "error_message": None,
            "started_at": None,
            "ended_at": None,
            "created_at": created,
            "updated_at": created,
        }
        _in_memory_runs[run_id] = run

        logger.info(f"[DeepAgents] Run queued: {run_id} agent={request.agent_slug}")
        return RunResponse(**run)

    async def get_run(self, run_id: str) -> RunResponse:
        run = _in_memory_runs.get(run_id)
        if not run:
            raise ValueError(f"Run not found: {run_id}")
        return RunResponse(**run)

    async def cancel_run(self, run_id: str, reason: str | None = None) -> None:
        run = _in_memory_runs.get(run_id)
        if run:
            run["cancel_requested"] = True
            run["status"] = "cancelled"
            run["error_message"] = reason or "user_requested"
            run["ended_at"] = _now_iso()
            obs.da_run_completed.labels(agent_slug=run["agent_slug"]).inc()

    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> RunResponse:
        run = _in_memory_runs.get(run_id)
        if not run:
            raise ValueError(f"Run not found: {run_id}")
        run["status"] = "queued"
        run["attempt_count"] += 1
        return RunResponse(**run)

    async def list_runs(self, thread_id: str, limit: int = 50) -> list[RunSummary]:
        runs = [
            RunSummary(
                id=r["id"],
                conversation_thread_id=r["conversation_thread_id"],
                agent_slug=r["agent_slug"],
                status=r["status"],
                attempt_count=r.get("attempt_count", 0),
                created_at=r.get("created_at", ""),
            )
            for r in _in_memory_runs.values()
            if r["conversation_thread_id"] == thread_id
        ]
        runs.sort(key=lambda x: x.created_at, reverse=True)
        return runs[:limit]

    def stream_run(self, run_id: str, resume_from_seq: int | None = None):
        async def _stream():
            run = _in_memory_runs.get(run_id)
            if not run:
                return
            yield StreamEvent(
                event_type="run_created",
                payload={"agent_slug": run["agent_slug"]},
                run_id=run_id,
                seq=1,
                timestamp=_now_iso(),
            )
            if run["status"] == "completed":
                yield StreamEvent(
                    event_type="run_completed",
                    payload={"result": run.get("execution_history", [{"content": "Run completed"}])[-1].get("content", "")},
                    run_id=run_id,
                    seq=2,
                    timestamp=_now_iso(),
                )

        return _stream()

    async def health(self) -> EngineHealth:
        return EngineHealth(
            engine_slug=self.engine_slug,
            status="ok",
            scheduler_running=True,
            active_workers=1,
            queued_runs=sum(1 for r in _in_memory_runs.values() if r["status"] == "queued"),
            active_runs=sum(1 for r in _in_memory_runs.values() if r["status"] == "running"),
            db_ok=True,
            version="0.1.0",
        )