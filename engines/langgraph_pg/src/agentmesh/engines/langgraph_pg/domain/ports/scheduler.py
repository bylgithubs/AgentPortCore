from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class SchedulerPort(Protocol):
    """调度器抽象。纯调度职责：接收 Run 请求、入队、跨节点广播、分发。

    设计原则：Scheduler 只做调度，不直接执行 Run。
    Worker 独立持有 dispatch loop，调用 pop_next_run() 取出后交给 RunExecutor 执行。
    """

    @property
    def is_running(self) -> bool: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def submit_run(self, run_id: str) -> None: ...

    async def pop_next_run(self) -> str | None: ...

    async def cancel(self, run_id: str) -> None: ...
