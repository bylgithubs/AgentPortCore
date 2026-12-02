from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.entities.run import Run
from agentportcore.engine.domain.ports.run_repository import RunRepositoryPort


class PostgresRunRepository(RunRepositoryPort):
    """PostgreSQL Run 仓储适配器（SQLAlchemy 实现）

    实现 domain 层 RunRepositoryPort 协议，
    将 domain 实体映射到 PostgreSQL 表结构。
    """

    def __init__(self) -> None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager

        self._db = db_manager

    async def get(self, run_id: str) -> Run | None:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            return self._to_entity(run) if run else None

    async def save(self, run: dict) -> None:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun

        async with self._db.session() as db:
            agent_run = AgentRun(**run)
            db.add(agent_run)
            await db.flush()

    async def update_status(self, run_id: str, status: str, **fields: Any) -> None:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with self._db.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run:
                run.status = status
                for key, value in fields.items():
                    setattr(run, key, value)

    async def acquire_lease(self, run_id: str, worker_id: str) -> bool:
        from sqlalchemy import text

        async with self._db.session() as db:
            result = await db.execute(
                text(
                    """
                    UPDATE agent_runs
                    SET status = 'running', owner_worker_id = :wid, lease_expires_at = NOW() + INTERVAL '60 seconds'
                    WHERE id = :rid AND status = 'queued'
                    """
                ),
                {"wid": worker_id, "rid": run_id},
            )
            return result.rowcount > 0

    async def release_lease(self, run_id: str, worker_id: str) -> None:
        from sqlalchemy import text

        async with self._db.session() as db:
            await db.execute(
                text(
                    "UPDATE agent_runs SET owner_worker_id = NULL, lease_expires_at = NULL "
                    "WHERE id = :rid AND owner_worker_id = :wid"
                ),
                {"rid": run_id, "wid": worker_id},
            )

    async def find_queued(self, limit: int) -> list[Run]:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(
                select(AgentRun).where(AgentRun.status == "queued").order_by(AgentRun.created_at.asc()).limit(limit)
            )
            return [self._to_entity(r) for r in result.scalars().all()]

    async def list_by_thread(self, thread_id: str) -> list[Run]:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with self._db.read_session() as db:
            result = await db.execute(
                select(AgentRun).where(AgentRun.conversation_thread_id == thread_id).order_by(AgentRun.created_at.asc())
            )
            return [self._to_entity(r) for r in result.scalars().all()]

    async def update_manifest(self, run_id: str, manifest: dict, fingerprint: str) -> None:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with self._db.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run:
                run.manifest = manifest
                run.manifest_fingerprint = fingerprint

    async def cancel_run(self, run_id: str) -> bool:
        from agentportcore.engine.infrastructure.postgres.database import utc_now
        from agentportcore.engine.infrastructure.postgres.models import TERMINAL_RUN_STATUSES, AgentRun
        from sqlalchemy import select

        async with self._db.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            run = result.scalar_one_or_none()
            if run is None:
                return False
            if run.status in TERMINAL_RUN_STATUSES:
                return False
            run.cancel_requested = True
            if run.status == "queued":
                run.status = "cancelled"
                run.finished_at = utc_now()
                run.execution_history = [
                    *(run.execution_history or []),
                    {"outcome": "cancelled_before_start", "finished_at": utc_now().isoformat()},
                ]
            return True

    async def update_checkpoint_thread_id(self, run_id: str, checkpoint_thread_id: str) -> None:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with self._db.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run:
                run.checkpoint_thread_id = checkpoint_thread_id

    @staticmethod
    def _to_entity(model: Any) -> Run:
        from uuid import UUID

        from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel
        from agentportcore.engine.domain.value_objects.run_status import RunStatus, RunType

        if model is None:
            return Run()
        try:
            run_id = UUID(str(model.id))
        except Exception:
            run_id = model.id
        complexity_raw = getattr(model, "complexity_level", None)
        try:
            complexity_level = ComplexityLevel(complexity_raw) if complexity_raw else ComplexityLevel.L2_MODERATE
        except (ValueError, TypeError):
            complexity_level = ComplexityLevel.L2_MODERATE
        try:
            return Run(
                id=run_id,
                uid=getattr(model, "uid", "") or "",
                project_id=getattr(model, "project_id", None),
                conversation_thread_id=(str(model.conversation_thread_id) if model.conversation_thread_id else None),
                agent_slug=getattr(model, "agent_slug", "") or "",
                instance_id=getattr(model, "instance_id", None),
                status=RunStatus(model.status) if getattr(model, "status", None) else RunStatus.QUEUED,
                run_type=RunType(model.run_type) if getattr(model, "run_type", None) else RunType.CHAT,
                owner_worker_id=getattr(model, "owner_worker_id", None),
                lease_expires_at=getattr(model, "lease_expires_at", None),
                input_payload=getattr(model, "input_payload", None) or {},
                plan_type=getattr(model, "plan_type", None),
                plan_data=getattr(model, "plan_data", None) or {},
                complexity_level=complexity_level,
                output_preview=getattr(model, "output_preview", None) or "",
                error_type=getattr(model, "error_type", None),
                error_message=getattr(model, "error_message", None),
                checkpoint_thread_id=getattr(model, "checkpoint_thread_id", None),
                checkpoint_ref=getattr(model, "checkpoint_ref", None),
                manifest=getattr(model, "manifest", None) or {},
                manifest_fingerprint=getattr(model, "manifest_fingerprint", None) or "",
                execution_history=getattr(model, "execution_history", None) or [],
                created_by_run_id=getattr(model, "created_by_run_id", None),
                subagent_thread_relation_id=getattr(model, "parent_thread_id", None),
                created_at=getattr(model, "created_at", None),
                started_at=getattr(model, "started_at", None),
                completed_at=getattr(model, "finished_at", None),
                token_usage=getattr(model, "token_usage", None) or {},
            )
        except Exception:
            return Run(
                id=run_id,
                uid=getattr(model, "uid", "") or "",
                agent_slug=getattr(model, "agent_slug", "") or "",
                status=RunStatus.QUEUED,
                input_payload=getattr(model, "input_payload", None) or {},
            )

    @staticmethod
    def _to_dict(model: Any) -> dict:
        if model is None:
            return {}
        return {
            "id": str(model.id),
            "uid": model.uid,
            "project_id": model.project_id,
            "conversation_thread_id": str(model.conversation_thread_id) if model.conversation_thread_id else None,
            "agent_slug": model.agent_slug,
            "status": model.status,
            "run_type": model.run_type,
            "owner_worker_id": model.owner_worker_id,
            "lease_expires_at": model.lease_expires_at.isoformat() if model.lease_expires_at else None,
            "input_payload": model.input_payload,
            "plan_type": model.plan_type,
            "plan_data": model.plan_data,
            "output_preview": model.output_preview,
            "error_type": model.error_type,
            "error_message": model.error_message,
            "checkpoint_thread_id": model.checkpoint_thread_id,
            "checkpoint_ref": model.checkpoint_ref,
            "manifest": model.manifest,
            "manifest_fingerprint": model.manifest_fingerprint,
            "execution_history": model.execution_history,
            "created_at": model.created_at.isoformat() if model.created_at else None,
            "started_at": model.started_at.isoformat() if model.started_at else None,
            "completed_at": getattr(model, "finished_at", None),
        }
