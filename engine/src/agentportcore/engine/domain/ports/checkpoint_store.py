from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable


@runtime_checkable
class CheckpointStorePort(Protocol):
    async def initialize(self) -> None: ...

    async def save(
        self,
        *,
        thread_id: str,
        checkpoint_id: str | None = None,
        state: dict[str, Any],
        parent_id: str | None = None,
        full: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> str: ...

    async def load(self, *, thread_id: str, checkpoint_id: str | None = None) -> dict[str, Any] | None: ...

    async def list_checkpoints(self, *, thread_id: str, limit: int = 50) -> list[dict[str, Any]]: ...

    async def info(self, *, thread_id: str) -> dict[str, Any]: ...

    async def delete_thread(self, *, thread_id: str) -> int: ...

    async def evict_expired(self, *, ttl_seconds: int) -> int: ...

    async def evict_old_versions(self, *, keep_per_thread: int) -> int: ...

    async def soft_delete_thread(self, thread_id: str) -> int: ...

    async def restore_thread_from_trash(self, thread_id: str) -> int: ...

    async def purge_soft_deleted(self, *, grace_days: int = 7) -> int: ...

    async def run_janitor(
        self, *, ttl_seconds: int, keep_per_thread: int
    ) -> dict[str, int]: ...

    async def start_janitor_loop(
        self, *, ttl_seconds: int, keep_per_thread: int, interval_seconds: int
    ) -> Any: ...

    def snapshot(self) -> dict[str, Any]: ...


class NullCheckpointStore:
    async def initialize(self) -> None: ...
    async def save(self, **kwargs: Any) -> str:
        return "cp_null"
    async def load(self, **kwargs: Any) -> dict[str, Any] | None:
        return None
    async def list_checkpoints(self, **kwargs: Any) -> list[dict[str, Any]]:
        return []
    async def info(self, **kwargs: Any) -> dict[str, Any]:
        return {"thread_id": "", "checkpoint_count": 0, "latest": None, "use_pg": False}
    async def delete_thread(self, **kwargs: Any) -> int:
        return 0
    async def evict_expired(self, **kwargs: Any) -> int:
        return 0
    async def evict_old_versions(self, **kwargs: Any) -> int:
        return 0
    async def soft_delete_thread(self, *args: Any, **kwargs: Any) -> int:
        return 0
    async def restore_thread_from_trash(self, *args: Any, **kwargs: Any) -> int:
        return 0
    async def purge_soft_deleted(self, **kwargs: Any) -> int:
        return 0
    async def run_janitor(self, **kwargs: Any) -> dict[str, int]:
        return {"evicted_expired": 0, "remaining_after_evict": 0, "purged_soft_deleted": 0}
    async def start_janitor_loop(self, **kwargs: Any) -> Any:
        import asyncio
        return asyncio.current_task()
    def snapshot(self) -> dict[str, Any]:
        return {"null": True}