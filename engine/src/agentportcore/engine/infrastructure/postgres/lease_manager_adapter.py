from __future__ import annotations

from agentportcore.engine.domain.ports.lease_manager import LeaseManagerPort


class PostgresLeaseManager(LeaseManagerPort):
    def __init__(self, worker_id: str) -> None:
        self._worker_id = worker_id

    @property
    def worker_id(self) -> str:
        return self._worker_id

    async def acquire_lease(self, run_id: str) -> bool:
        from agentportcore.engine.infrastructure.postgres.lease_manager import mark_run_running

        return await mark_run_running(run_id, self._worker_id)

    async def renew_lease(self, run_id: str) -> bool:
        from agentportcore.engine.infrastructure.postgres.lease_manager import renew_run_lease

        return await renew_run_lease(run_id, self._worker_id)

    async def release_lease(self, run_id: str) -> None:
        from agentportcore.engine.infrastructure.postgres.lease_manager import release_run_lease_for_retry

        await release_run_lease_for_retry(run_id, self._worker_id)

    async def mark_run_terminal(
        self,
        run_id: str,
        status: str,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
        token_usage: dict | None = None,
        output_preview: str | None = None,
    ) -> None:
        from agentportcore.engine.infrastructure.postgres.lease_manager import mark_run_terminal as _mark

        await _mark(
            run_id,
            status,
            error_type=error_type,
            error_message=error_message,
            token_usage=token_usage,
            output_preview=output_preview,
            worker_id=self._worker_id,
        )

    def create_run_context(self, run_id: str):
        from agentportcore.engine.infrastructure.postgres.lease_manager import RunContext

        return RunContext(run_id=run_id, worker_id=self._worker_id)
