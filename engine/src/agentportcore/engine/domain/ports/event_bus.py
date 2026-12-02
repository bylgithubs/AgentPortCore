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
    namespace: str = "wf"


def format_namespaced_event(event_type: str, namespace: str = "wf") -> str:
    """按命名空间前缀格式化 event_type.

    wf.{run_id}.{event_type} / kernel.{run_id}.{event_type}
    子流程: wf.{parent_run_id}.subflow.{subflow_run_id}.{event_type}
    """
    if not namespace or namespace == "wf":
        return event_type
    return f"{namespace}.{event_type}"


@runtime_checkable
class EventBusPort(Protocol):
    async def publish(
        self,
        run_id: str,
        event_type: str,
        payload: dict,
        *,
        thread_id: str | None = None,
        namespace: str = "wf",
    ) -> None: ...

    async def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict]: ...

    async def subscribe_queue(self, run_id: str, resume_from_seq: int | None = None) -> asyncio.Queue[StreamEvent]: ...

    async def unsubscribe(self, run_id: str, queue: asyncio.Queue[StreamEvent] | None = None) -> None: ...
