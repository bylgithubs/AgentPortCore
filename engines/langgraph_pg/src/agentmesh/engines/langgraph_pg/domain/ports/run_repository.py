from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class RunRepositoryPort(Protocol):
    """Run 存储抽象。"""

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
    ) -> dict: ...

    async def get_run(self, run_id: str) -> dict | None: ...

    async def mark_queued(self, run_id: str) -> None: ...

    async def mark_running(self, run_id: str, worker_id: str) -> None: ...

    async def mark_terminal(
        self,
        run_id: str,
        status: str,
        error_type: str | None = None,
        error_message: str | None = None,
    ) -> None: ...

    async def mark_cancel_requested(self, run_id: str) -> None: ...

    async def update_execution_history(self, run_id: str, history: list[dict]) -> None: ...

    async def update_token_usage(self, run_id: str, usage: dict[str, int]) -> None: ...

    async def list_runs_by_thread(self, thread_id: str, limit: int = 50) -> list[dict]: ...

    async def list_queued_runs(self, limit: int = 100) -> list[dict]: ...

    async def list_expired_leases(self, limit: int = 100) -> list[dict]: ...

    async def count_by_status(self, status: str) -> int: ...
