from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING, Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.ports.event_bus import StreamEvent, format_namespaced_event
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from loguru import logger
from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

_TERMINAL_EVENTS = frozenset(("run_completed", "run_failed", "run_cancelled", "run_interrupted"))


def _normalize_run_id(run_id: str) -> str:
    if "-" in run_id and len(run_id) == 36:
        try:
            from uuid import UUID
            return UUID(run_id).hex
        except Exception:
            pass
    return run_id


class MemoryEventBus:
    """纯内存 asyncio.Queue 事件总线（本地模式）"""

    def __init__(self, history_max: int | None = None) -> None:
        try:
            if history_max is None:
                history_max = get_settings().memory_event_history_max
        except Exception:
            history_max = 5000
        self._HISTORY_MAX = history_max
        self._queues: dict[str, asyncio.Queue[StreamEvent]] = {}
        self._subscribers: dict[str, set[asyncio.Queue[StreamEvent]]] = {}
        self._seq_counters: dict[str, int] = {}
        self._history: dict[str, list[StreamEvent]] = {}
        self._post_publish_hooks: list[Callable[[str, str, dict], Any]] = []

    def add_post_publish_hook(self, hook: Callable[[str, str, dict], Any]) -> None:
        self._post_publish_hooks.append(hook)

    async def publish(
        self,
        run_id: str,
        event_type: str,
        payload: dict,
        *,
        thread_id: str | None = None,
        namespace: str = "wf",
    ) -> None:
        run_id = _normalize_run_id(run_id)
        namespaced_type = format_namespaced_event(event_type, namespace)
        seq = self._seq_counters.get(run_id, 0) + 1
        self._seq_counters[run_id] = seq
        event = StreamEvent(
            event_type=namespaced_type,
            payload=payload,
            seq=seq,
            thread_id=thread_id,
            timestamp=json.dumps({"ts": asyncio.get_event_loop().time()}),
            namespace=namespace,
        )
        self._history.setdefault(run_id, []).append(event)
        hist = self._history[run_id]
        if len(hist) > self._HISTORY_MAX:
            self._history[run_id] = hist[-self._HISTORY_MAX :]
        if run_id not in self._queues:
            self._queues[run_id] = asyncio.Queue()
        self._queues[run_id].put_nowait(event)
        for sub_queue in list(self._subscribers.get(run_id, [])):
            with contextlib.suppress(Exception):
                sub_queue.put_nowait(event)
        if event_type in ("assistant_message", "run_completed", "run_started", "run_failed") or seq == 1:
            logger.debug(
                f"[EB.publish] run={run_id} seq={seq} type={event_type} "
                f"subs={len(self._subscribers.get(run_id, []))} hist={len(hist)}"
            )
        for hook in self._post_publish_hooks:
            try:
                result = hook(run_id, event_type, payload)
                if asyncio.iscoroutine(result):
                    safe_create_task(result, name=f"pg_event_hook:{run_id}:{event_type}")
            except Exception as exc:
                logger.debug(f"post_publish_hook error (non-critical): {exc}")

    async def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict]:
        run_id = _normalize_run_id(run_id)
        if run_id not in self._queues:
            self._queues[run_id] = asyncio.Queue()
        q = self._queues[run_id]
        while True:
            event = await q.get()
            if resume_from_seq is not None and event.seq <= resume_from_seq:
                continue
            yield {
                "event_type": event.event_type,
                "payload": event.payload,
                "seq": event.seq,
                "thread_id": event.thread_id,
            }
            if event.event_type in _TERMINAL_EVENTS:
                break

    async def subscribe_queue(self, run_id: str, resume_from_seq: int | None = None) -> asyncio.Queue[StreamEvent]:
        run_id = _normalize_run_id(run_id)
        q: asyncio.Queue[StreamEvent] = asyncio.Queue()
        self._subscribers.setdefault(run_id, set()).add(q)
        if run_id not in self._queues:
            self._queues[run_id] = asyncio.Queue()
        from_seq = resume_from_seq if resume_from_seq is not None else 0
        replayed = 0
        for event in self._history.get(run_id, []):
            if event.seq > from_seq:
                q.put_nowait(event)
                replayed += 1
        logger.debug(
            f"[EB.subscribe] run={run_id} resume_from_seq={resume_from_seq} "
            f"replayed={replayed} total_hist={len(self._history.get(run_id, []))} "
            f"subscribers={len(self._subscribers.get(run_id, []))}"
        )
        return q

    async def unsubscribe(self, run_id: str, queue: asyncio.Queue[StreamEvent] | None = None) -> None:
        run_id = _normalize_run_id(run_id)
        if queue is not None:
            subs = self._subscribers.get(run_id)
            if subs:
                subs.discard(queue)
                if not subs:
                    del self._subscribers[run_id]
        else:
            self._queues.pop(run_id, None)
            self._seq_counters.pop(run_id, None)
            self._subscribers.pop(run_id, None)
            self._history.pop(run_id, None)

    async def consume(self, run_id: str) -> AsyncIterator[StreamEvent]:
        run_id = _normalize_run_id(run_id)
        if run_id not in self._queues:
            self._queues[run_id] = asyncio.Queue()
        q = self._queues[run_id]
        while True:
            event = await q.get()
            yield event
            if event.event_type in _TERMINAL_EVENTS:
                break

    async def replay_events(self, run_id: str, from_seq: int = 0) -> list[dict]:
        run_id = _normalize_run_id(run_id)
        history = self._history.get(run_id, [])
        return [
            {
                "seq": e.seq,
                "event_type": e.event_type,
                "payload": e.payload,
                "thread_id": e.thread_id,
            }
            for e in history
            if e.seq > from_seq
        ]


class PgPersistentEventBus:
    """PostgreSQL 持久化事件总线（分布式模式）

    核心设计：
    1. 事件写入 run_events 表（持久化）
    2. pg_notify 推送轻量通知
    3. 订阅方可以通过 resume_from_seq 实现断点恢复
    """

    def __init__(self) -> None:
        self._local: MemoryEventBus = MemoryEventBus()
        self._pg_conn: Any = None
        self._persist_tasks: set[asyncio.Task] = set()

    def add_post_publish_hook(self, hook: Callable[[str, str, dict], Any]) -> None:
        self._local.add_post_publish_hook(hook)

    async def publish(
        self,
        run_id: str,
        event_type: str,
        payload: dict,
        *,
        thread_id: str | None = None,
        namespace: str = "wf",
    ) -> None:
        run_id = _normalize_run_id(run_id)
        await self._local.publish(run_id, event_type, payload, thread_id=thread_id, namespace=namespace)
        namespaced_type = format_namespaced_event(event_type, namespace)
        task = safe_create_task(self._persist(run_id, namespaced_type, payload, thread_id))
        self._persist_tasks.add(task)
        task.add_done_callback(self._persist_tasks.discard)

    async def subscribe(self, run_id: str, resume_from_seq: int | None = None) -> AsyncIterator[dict]:
        run_id = _normalize_run_id(run_id)
        if resume_from_seq is not None and resume_from_seq > 0:
            async for event in self._replay_from_db(run_id, resume_from_seq):
                yield event
        async for event in self._local.subscribe(run_id, None):
            yield event

    async def subscribe_queue(self, run_id: str, resume_from_seq: int | None = None) -> asyncio.Queue[StreamEvent]:
        run_id = _normalize_run_id(run_id)
        q = await self._local.subscribe_queue(run_id, resume_from_seq)
        from_seq = resume_from_seq if resume_from_seq is not None else 0
        try:
            local_seq_max = max((e.seq for e in self._local._history.get(run_id, [])), default=0)
            async for row_dict in self._replay_from_db(run_id, max(from_seq, local_seq_max)):
                await q.put(
                    StreamEvent(
                        event_type=row_dict["event_type"],
                        payload=row_dict["payload"],
                        seq=row_dict["seq"],
                        thread_id=row_dict["thread_id"],
                    )
                )
        except Exception as exc:
            logger.debug(f"pg replay into queue failed (non-critical): {exc}")
        return q

    async def unsubscribe(self, run_id: str, queue: asyncio.Queue[StreamEvent] | None = None) -> None:
        run_id = _normalize_run_id(run_id)
        await self._local.unsubscribe(run_id, queue)

    async def consume(self, run_id: str) -> AsyncIterator[StreamEvent]:
        run_id = _normalize_run_id(run_id)
        async for event in self._local.consume(run_id):
            yield event

    async def replay_events(self, run_id: str, from_seq: int = 0) -> list[dict]:
        run_id = _normalize_run_id(run_id)
        results: list[dict] = []
        async for event in self._replay_from_db(run_id, from_seq):
            results.append(event)
        local_results = await self._local.replay_events(run_id, from_seq)
        existing_seqs = {e["seq"] for e in results}
        for le in local_results:
            if le["seq"] not in existing_seqs:
                results.append(le)
        results.sort(key=lambda e: e.get("seq", 0))
        return results

    async def _persist(self, run_id: str, event_type: str, payload: dict, thread_id: str | None) -> None:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.session() as db:
                await db.execute(
                    text(
                        """
                        INSERT INTO run_events (run_id, seq, event_type, payload, thread_id)
                        VALUES (:run_id,
                                COALESCE((SELECT MAX(seq) FROM run_events WHERE run_id = :run_id), 0) + 1,
                                :event_type,
                                CAST(:payload AS jsonb),
                                :thread_id)
                        """
                    ),
                    {
                        "run_id": str(run_id),
                        "event_type": event_type,
                        "payload": json.dumps(payload, default=str),
                        "thread_id": str(thread_id) if thread_id else None,
                    },
                )
                await db.execute(
                    text("SELECT pg_notify('run_event', :payload)"),
                    {"payload": json.dumps({"run_id": run_id, "event": event_type})},
                )
        except Exception as exc:
            logger.debug(f"pg event persist failed (non-critical): {exc}")

    async def _replay_from_db(self, run_id: str, from_seq: int) -> AsyncIterator[dict]:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            async with db_manager.read_session() as db:
                result = await db.execute(
                    text(
                        "SELECT seq, event_type, payload, thread_id FROM run_events "
                        "WHERE run_id = :run_id AND seq > :from_seq ORDER BY seq ASC"
                    ),
                    {"run_id": str(run_id), "from_seq": from_seq},
                )
                for row in result:
                    yield {
                        "seq": row[0],
                        "event_type": row[1],
                        "payload": row[2] if isinstance(row[2], dict) else json.loads(row[2]),
                        "thread_id": str(row[3]) if row[3] else None,
                    }
        except Exception as exc:
            logger.debug(f"pg event replay failed (non-critical): {exc}")


class EventBusFactory:
    """事件总线工厂（根据配置选择后端）"""

    @staticmethod
    def create() -> MemoryEventBus | PgPersistentEventBus:
        settings = get_settings()
        backend = getattr(settings, "event_bus_backend", "memory")
        if backend == "pg_persist":
            return PgPersistentEventBus()
        return MemoryEventBus()


event_bus = EventBusFactory.create()
