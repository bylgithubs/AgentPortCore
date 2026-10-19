from __future__ import annotations

from datetime import datetime, timedelta

from agentmesh.engines.langgraph_pg.domain.value_objects.run_context import RunContext
from agentmesh.engines.langgraph_pg.infrastructure.postgres.models import AgentRun
from agentmesh.shared.config.settings import get_settings
from agentmesh.shared.database.pool import get_async_session_factory
from sqlalchemy import update


class PostgresLeaseManager:
    """LeaseManagerPort 实现（CAS + 续租 + 收敛）。"""

    def __init__(self):
        self.factory = get_async_session_factory()
        self.settings = get_settings()
        self._contexts: dict[str, RunContext] = {}

    async def acquire_lease(self, run_id: str, worker_id: str) -> bool:
        """CAS 抢占 lease。受影响行数 = 1 → 成功。"""
        now = datetime.utcnow()
        lease_expiry = now + timedelta(seconds=self.settings.LEASE_TTL_SECONDS)

        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(
                    AgentRun.id == run_id,
                    AgentRun.status == "queued",
                    ~AgentRun.cancel_requested,
                    # CAS guard: 只抢 queued 且未被持有 或 已过期 的
                    (AgentRun.owner_worker_id.is_(None)) | (AgentRun.lease_expires_at < now),
                )
                .values(
                    status="running",
                    owner_worker_id=worker_id,
                    lease_expires_at=lease_expiry,
                    attempt_count=AgentRun.attempt_count + 1,
                    updated_at=now,
                )
            )
            result = await session.execute(stmt)
            await session.commit()
            acquired = result.rowcount == 1

            if acquired:
                ctx = self._contexts.get(run_id)
                if ctx is None or ctx.worker_id != worker_id:
                    ctx = RunContext(run_id=run_id, worker_id=worker_id)
                    self._contexts[run_id] = ctx

            return acquired

    async def renew_lease(self, run_id: str, worker_id: str) -> bool:
        """心跳续租。只给自己续租（CAS guard）。"""
        now = datetime.utcnow()
        lease_expiry = now + timedelta(seconds=self.settings.LEASE_TTL_SECONDS)

        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(
                    AgentRun.id == run_id,
                    AgentRun.owner_worker_id == worker_id,  # CAS guard
                    AgentRun.status == "running",
                )
                .values(lease_expires_at=lease_expiry, updated_at=now)
            )
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount == 1

    async def release_lease(self, run_id: str, worker_id: str) -> None:
        async with self.factory() as session:
            stmt = (
                update(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.owner_worker_id == worker_id)
                .values(owner_worker_id=None, lease_expires_at=None, updated_at=datetime.utcnow())
            )
            await session.execute(stmt)
            await session.commit()

        self._contexts.pop(run_id, None)

    async def mark_run_terminal(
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

        self._contexts.pop(run_id, None)

    async def create_run_context(self, run_id: str) -> RunContext:
        ctx = self._contexts.get(run_id)
        if ctx is None:
            from agentmesh.shared.config.settings import get_settings

            ctx = RunContext(run_id=run_id, worker_id=get_settings().WORKER_ID)
            self._contexts[run_id] = ctx
        return ctx

    def remove_context(self, run_id: str) -> None:
        self._contexts.pop(run_id, None)
