from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LeaseManagerPort(Protocol):
    """Lease 管理抽象。"""

    async def acquire_lease(self, run_id: str, worker_id: str) -> bool: ...

    async def renew_lease(self, run_id: str, worker_id: str) -> bool: ...

    async def release_lease(self, run_id: str, worker_id: str) -> None: ...

    async def mark_run_terminal(
        self, run_id: str, status: str, error_type: str | None = None, error_message: str | None = None
    ) -> None: ...

    async def create_run_context(self, run_id: str) -> Any: ...
