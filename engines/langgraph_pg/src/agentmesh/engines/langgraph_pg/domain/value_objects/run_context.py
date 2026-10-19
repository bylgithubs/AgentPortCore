from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RunContext:
    """Run 执行上下文：心跳 + 取消事件 + lease_lost 信号。"""

    run_id: str
    worker_id: str
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    lease_lost_event: asyncio.Event = field(default_factory=asyncio.Event)
    metadata: dict[str, Any] = field(default_factory=dict)

    async def wait_for_cancel(self, timeout: float | None = None) -> bool:
        try:
            return await asyncio.wait_for(self.cancel_event.wait(), timeout=timeout)
        except TimeoutError:
            return False

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def mark_lease_lost(self) -> None:
        self.lease_lost_event.set()

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    @property
    def is_lease_lost(self) -> bool:
        return self.lease_lost_event.is_set()
