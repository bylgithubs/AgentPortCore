from __future__ import annotations

from datetime import datetime

from agentmesh.engines.langgraph_pg.infrastructure.postgres.models import AgentRun
from agentmesh.shared.database.pool import get_async_session_factory
from sqlalchemy import func, select, update


class PostgresRunRepository:
    """RunRepositoryPort 实现。"""

    def __init__(self):
        self.factory = get_async_session_factory()

    def _to_dict(self, run: AgentRun) -> dict:
        return {
            "id": run.id,
            "conversation_thread_id": run.conversation_thread_id,
            "uid": run.uid,
            "agent_slug": run.agent_slug,
            "project_id": run.project_id,
            "status": run.status,
            "run_type": run.run_type,
            "created_by_run_id": run.created_by_run_id,
            "parent_thread_id": run.parent_thread_id,
            "owner_worker_id": run.owner_worker_id,
            "lease_expires_at": run.lease_expires_at.isoformat() if run.lease_expires_at else None,
            "cancel_requested": run.cancel_requested,
            "checkpoint_thread_id": run.checkpoint_thread_id,
            "input_payload": run.input_payload,
            "owner_info": run.owner_info,
            "execution_history": run.execution_history,
            "execution_tree": run.execution_tree,
            "manifest": run.manifest,
            "manifest_fingerprint": run.manifest_fingerprint,
            "attempt_count": run.attempt_count,
            "max_retries": run.max_retries,
            "token_usage": run.token_usage,
            "error_type": run.error_type,
            "error_message": run.error_message,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "ended_at": run.ended_at.isoformat() if run.ended_at else None,
            "created_at": run.created_at.isoformat(),
            "updated_at": run.updated_at.isoformat(),
        }

    async def create_run(
        self,
        run_id: str,
        conversation_thread_id: str,
        uid: str,
        agent_slug: str,
        input_payload: dict | None = None,
        project_id: int | None = None,
        max_retries: int | None = None,
        parent_run_id: str | None = None,
        parent_thread_id: str | None = None,
    ) -> dict:
        now = datetime.utcnow()
        run = AgentRun(
            id=run_id,
            conversation_thread_id=conversation_thread_id,
            uid=uid,
            agent_slug=agent_slug,
            project_id=project_id,
            status="queued",
            input_payload=input_payload or {},
            max_retries=max_retries or 2,
            created_by_run_id=parent_run_id,
            parent_thread_id=parent_thread_id,
            created_at=now,
            updated_at=now,
        )
        async with self.factory() as session:
            session.add(run)
            await session.commit()
        return await self.get_run(run_id)

    async def get_run(self, run_id: str) -> dict | None:
        async with self.factory() as session:
            result = await session.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            return self._to_dict(run) if run else None

    async def mark_queued(self, run_id: str) -> None:
        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(
                    status="queued",
                    owner_worker_id=None,
                    lease_expires_at=None,
                    cancel_requested=False,
                    updated_at=datetime.utcnow(),
                )
            )
            await session.execute(stmt)
            await session.commit()

    async def mark_running(self, run_id: str, worker_id: str) -> None:
        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(
                    status="running",
                    owner_worker_id=worker_id,
                    started_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
            await session.execute(stmt)
            await session.commit()

    async def mark_terminal(
        self, run_id: str, status: str, error_type: str | None = None, error_message: str | None = None
    ) -> None:
        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(
                    status=status,
                    owner_worker_id=None,
                    lease_expires_at=None,
                    ended_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                    error_type=error_type,
                    error_message=error_message,
                )
            )
            await session.execute(stmt)
            await session.commit()

    async def mark_cancel_requested(self, run_id: str) -> None:
        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(cancel_requested=True, updated_at=datetime.utcnow())
            )
            await session.execute(stmt)
            await session.commit()

    async def update_execution_history(self, run_id: str, history: list[dict]) -> None:
        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(execution_history=history, updated_at=datetime.utcnow())
            )
            await session.execute(stmt)
            await session.commit()

    async def update_token_usage(self, run_id: str, usage: dict[str, int]) -> None:
        async with self.factory() as session:
            stmt = update(AgentRun).where(AgentRun.id == run_id).values(token_usage=usage, updated_at=datetime.utcnow())
            await session.execute(stmt)
            await session.commit()

    async def list_runs_by_thread(self, thread_id: str, limit: int = 50) -> list[dict]:
        async with self.factory() as session:
            result = await session.execute(
                select(AgentRun)
                .where(AgentRun.conversation_thread_id == thread_id)
                .order_by(AgentRun.created_at.desc())
                .limit(limit)
            )
            return [self._to_dict(r) for r in result.scalars().all()]

    async def list_queued_runs(self, limit: int = 100) -> list[dict]:
        async with self.factory() as session:
            result = await session.execute(
                select(AgentRun)
                .where(AgentRun.status == "queued", ~AgentRun.cancel_requested)
                .order_by(AgentRun.created_at.asc())
                .limit(limit)
            )
            return [self._to_dict(r) for r in result.scalars().all()]

    async def list_expired_leases(self, limit: int = 100) -> list[dict]:
        async with self.factory() as session:
            now = datetime.utcnow()
            result = await session.execute(
                select(AgentRun)
                .where(
                    AgentRun.status == "running",
                    AgentRun.lease_expires_at < now,
                    ~AgentRun.cancel_requested,
                    AgentRun.owner_worker_id.isnot(None),
                )
                .order_by(AgentRun.lease_expires_at.asc())
                .limit(limit)
            )
            return [self._to_dict(r) for r in result.scalars().all()]

    async def count_by_status(self, status: str) -> int:
        async with self.factory() as session:
            result = await session.execute(select(func.count(AgentRun.id)).where(AgentRun.status == status))
            return result.scalar() or 0
