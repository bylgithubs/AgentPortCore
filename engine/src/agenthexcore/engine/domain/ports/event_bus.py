from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@dataclass
class StreamEvent:
    event_type: str
    payload: dict
    seq: int = 0
    thread_id: str | None = None
    timestamp: str = field(default_factory=str)


@runtime_checkable
class EventBusPort(Protocol):
    async def publish(self, run_id: str, event_type: str, payload: dict, *, thread_id: str | None = None) -> None: ...

    async def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict]: ...

    async def subscribe_queue(self, run_id: str, resume_from_seq: int | None = None) -> asyncio.Queue[StreamEvent]: ...

    async def unsubscribe(self, run_id: str, queue: asyncio.Queue[StreamEvent] | None = None) -> None: ...
