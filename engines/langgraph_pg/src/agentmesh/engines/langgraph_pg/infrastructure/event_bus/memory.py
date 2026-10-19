from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class MemoryEventBus:
    """本地 asyncio.Queue + 序列计数器。开发/单元测试用。"""

    def __init__(self):
        self._queues: dict[str, asyncio.Queue] = {}
        self._seq_counters: dict[str, int] = {}
        self._history: dict[str, list[dict]] = {}
        self._lock = asyncio.Lock()

    async def publish(
        self, run_id: str, event_type: str, payload: dict | None = None, thread_id: str | None = None
    ) -> int:
        async with self._lock:
            seq = self._seq_counters.get(run_id, 0) + 1
            self._seq_counters[run_id] = seq

            event = {
                "run_id": run_id,
                "event_type": event_type,
                "payload": payload or {},
                "thread_id": thread_id,
                "seq": seq,
                "timestamp": datetime.utcnow().isoformat(),
            }

            self._history.setdefault(run_id, []).append(event)

            for q in self._queues.get(run_id, []):
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(event)

        return seq

    def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict]:
        # 为简化，直接用 subscribe_queue
        return self.subscribe_queue(run_id)

    def subscribe_queue(self, run_id: str) -> AsyncIterator[dict]:
        queue = asyncio.Queue()
        self._queues.setdefault(run_id, []).append(queue)

        async def gen():
            try:
                while True:
                    event = await queue.get()
                    yield event
            finally:
                if run_id in self._queues and queue in self._queues[run_id]:
                    self._queues[run_id].remove(queue)

        return gen()

    async def get_events_since(self, run_id: str, seq: int) -> list[dict]:
        history = self._history.get(run_id, [])
        return [e for e in history if e["seq"] > seq]
