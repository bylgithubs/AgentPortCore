from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class CheckpointStorePort(Protocol):
    """Checkpoint 存储抽象。"""

    async def save(self, thread_id: str, checkpoint: Any, metadata: dict[str, Any] | None = None) -> str: ...

    async def load(self, thread_id: str) -> Any | None: ...

    async def replay(self, thread_id: str, checkpoint_id: str | None = None) -> Any: ...

    async def list_checkpoints(self, thread_id: str, limit: int = 50) -> list[dict[str, Any]]: ...
