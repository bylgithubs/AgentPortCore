from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LeaseManagerPort(Protocol):
    @property
    def worker_id(self) -> str: ...

    async def acquire_lease(self, run_id: str) -> bool: ...

    async def renew_lease(self, run_id: str) -> bool: ...

    async def release_lease(self, run_id: str) -> None: ...

    async def mark_run_terminal(
        self,
        run_id: str,
        status: str,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
        token_usage: dict | None = None,
        output_preview: str | None = None,
    ) -> None: ...

    def create_run_context(self, run_id: str) -> Any: ...
