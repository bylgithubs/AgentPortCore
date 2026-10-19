from __future__ import annotations

import asyncio
from dataclasses import dataclass, field


@dataclass
class RunContext:
    """Run 执行上下文（domain 层轻量契约）。

    只包含纯数据和公共 API 骨架，不含 DB/租约等 infrastructure 细节。
    infrastructure 层继承此类，添加 _watch_cancel / _heartbeat 等后台任务。
    application 层通过本类做类型注解，避免反向依赖 infrastructure。
    """

    run_id: str
    worker_id: str
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    lease_lost: bool = False

    async def start(self) -> None:
        """启动上下文生命周期（子类覆盖以启动后台任务）。"""

    async def close(self) -> None:
        """关闭上下文，停止所有后台任务（子类覆盖）。"""

    async def wait_cancelled(self) -> None:
        await self.cancel_event.wait()

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set() or self.lease_lost
