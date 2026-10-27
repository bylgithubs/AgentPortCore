from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


@runtime_checkable
class SchedulerPort(Protocol):
    """任务调度器端口 — 融合 QueuePort 三种排队策略路由."""

    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    async def submit_run(
        self,
        run_id: str,
        thread_id: str | None = None,
        queue_policy: str = "enqueue",
        priority: int = 0,
    ) -> bool: ...

    async def broadcast_new_run(self, run_id: str) -> None: ...
    def stats(self) -> dict[str, Any]: ...
    def set_task_handler(self, handler: Callable[[str], Awaitable[Any]]) -> None: ...
