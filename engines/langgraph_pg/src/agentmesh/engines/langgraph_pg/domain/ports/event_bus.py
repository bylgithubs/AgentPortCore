from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@runtime_checkable
class EventBusPort(Protocol):
    """事件流抽象。"""

    async def publish(
        self, run_id: str, event_type: str, payload: dict[str, Any] | None = None, thread_id: str | None = None
    ) -> int: ...

    def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict[str, Any]]: ...

    def subscribe_queue(self, run_id: str) -> AsyncIterator[dict[str, Any]]: ...

    async def get_events_since(self, run_id: str, seq: int) -> list[dict[str, Any]]: ...
