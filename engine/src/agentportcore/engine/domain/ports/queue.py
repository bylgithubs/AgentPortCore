from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

QueuePolicy = Literal["enqueue", "reject", "steer"]


@runtime_checkable
class QueuePort(Protocol):
    """统一排队端口, 支持 enqueue / reject / steer 三种排队策略."""

    async def enqueue(
        self,
        run_id: str,
        thread_id: str,
        policy: QueuePolicy = "enqueue",
        priority: int = 0,
    ) -> str: ...

    async def cancel(self, queued_request_id: str) -> bool: ...

    async def get_queue_status(self, thread_id: str) -> dict: ...
