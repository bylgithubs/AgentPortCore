from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import datetime
from typing import TYPE_CHECKING

from agentmesh.engines.langgraph_pg.config.settings import get_engine_settings
from agentmesh.engines.langgraph_pg.infrastructure.event_bus.memory import MemoryEventBus
from agentmesh.engines.langgraph_pg.infrastructure.postgres.models import RunEvent
from agentmesh.shared.database.pool import get_async_session_factory
from loguru import logger
from sqlalchemy import func, select

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class PgPersistentEventBus:
    """PgPersistentEventBus：run_events 表持久化 + pg_notify 轻量推送。"""

    def __init__(self):
        self.settings = get_engine_settings()
        self.factory = get_async_session_factory()
        self._memory = MemoryEventBus()
        self._pg_listener_task: asyncio.Task | None = None
        self._conn = None
        self._running = False

    async def publish(
        self, run_id: str, event_type: str, payload: dict | None = None, thread_id: str | None = None
    ) -> int:
        now = datetime.utcnow()

        async with self.factory() as session:
            result = await session.execute(
                select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == run_id)
            )
            seq = (result.scalar() or 0) + 1
            session.add(
                RunEvent(
                    run_id=run_id,
                    seq=seq,
                    event_type=event_type,
                    payload=payload or {},
                    thread_id=thread_id,
                    created_at=now,
                )
            )
            await session.commit()

        # pg_notify
        try:
            import asyncpg

            if self._conn is None:
                self.settings.__class__(
                    db_url=str(getattr(self.settings, "__db_url", "")),
                )
                from agentmesh.shared.config.settings import get_settings

                s = get_settings()
                url = s.DB_URL.replace("postgresql+asyncpg://", "postgresql://")
                if self._conn is None:
                    self._conn = await asyncpg.connect(url)

            channel = self.settings.PG_NOTIFY_RUN_EVENT_CHANNEL
            await self._conn.execute(
                f"SELECT pg_notify('{channel}', $1)",
                json.dumps({"run_id": run_id, "event_type": event_type, "seq": seq}),
            )
        except Exception as e:
            logger.warning(f"pg_notify failed: {e}")

        # 本地 queue（同 Worker 内订阅者立即收到）
        await self._memory.publish(run_id, event_type, payload, thread_id)

        return seq

    def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict]:
        queue: asyncio.Queue = asyncio.Queue(maxsize=4096)
        self._memory._queues.setdefault(run_id, []).append(queue)

        if resume_from_seq is not None and resume_from_seq > 0:
            replay_task = asyncio.create_task(self._replay_history(run_id, resume_from_seq, queue))
        else:
            replay_task = None

        async def gen():
            try:
                while True:
                    event = await queue.get()
                    yield event
            finally:
                if replay_task:
                    replay_task.cancel()
                if run_id in self._memory._queues and queue in self._memory._queues[run_id]:
                    self._memory._queues[run_id].remove(queue)

        return gen()

    def subscribe_queue(self, run_id: str) -> AsyncIterator[dict]:
        return self.subscribe(run_id)

    async def get_events_since(self, run_id: str, seq: int) -> list[dict]:
        async with self.factory() as session:
            result = await session.execute(
                select(RunEvent)
                .where(
                    RunEvent.run_id == run_id,
                    RunEvent.seq > seq,
                )
                .order_by(RunEvent.seq.asc())
            )
            return [
                {
                    "id": r.id,
                    "run_id": r.run_id,
                    "event_type": r.event_type,
                    "payload": r.payload,
                    "thread_id": r.thread_id,
                    "seq": r.seq,
                    "timestamp": r.created_at.isoformat(),
                }
                for r in result.scalars().all()
            ]

    async def _replay_history(self, run_id: str, from_seq: int, queue: asyncio.Queue) -> None:
        try:
            events = await self.get_events_since(run_id, from_seq)
            for e in events:
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(e)
        except Exception as e:
            logger.warning(f"Replay history failed: {e}")
