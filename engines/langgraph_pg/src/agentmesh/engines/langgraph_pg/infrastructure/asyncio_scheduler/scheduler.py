from __future__ import annotations

import asyncio
import json

from agentmesh.engines.langgraph_pg.config.settings import get_engine_settings
from agentmesh.engines.langgraph_pg.infrastructure.asyncio_scheduler.pg_listener import PgNotifyListener
from agentmesh.shared.config.settings import get_settings
from loguru import logger


class AsyncioTaskScheduler:
    """SchedulerPort 实现。

    纯调度职责：本地 asyncio.Queue 缓冲 + PG LISTEN/NOTIFY 跨节点广播。
    不直接执行 Run，Worker 独立 dispatch loop 调用 pop_next_run() 取出后执行。
    """

    def __init__(self, pg_notify_channel: str | None = None):
        self.settings = get_settings()
        self.es = get_engine_settings()
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=self.es.DEFAULT_QUEUE_CAPACITY)
        self._canceled: set[str] = set()
        self._submitted: set[str] = set()
        self._running = False
        self._listener: PgNotifyListener | None = None
        self._listen_task: asyncio.Task | None = None
        self._channel = pg_notify_channel or self.es.PG_NOTIFY_NEW_RUN_CHANNEL

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running:
            return
        self._running = True

        if self.settings.SCHEDULER_MODE == "distributed":
            self._listener = PgNotifyListener(
                db_url=self.settings.DB_URL,
                channel=self._channel,
                on_notify=self._on_pg_notify,
            )
            await self._listener.start()
            logger.info(f"AsyncioTaskScheduler started (distributed, channel={self._channel})")
        else:
            logger.info("AsyncioTaskScheduler started (local-only)")

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False

        if self._listener:
            await self._listener.stop()
            self._listener = None

        self._submitted.clear()
        self._canceled.clear()
        logger.info("AsyncioTaskScheduler stopped")

    def _on_pg_notify(self, run_id: str) -> None:
        if run_id in self._canceled:
            return
        if run_id in self._submitted:
            return
        try:
            self._queue.put_nowait(run_id)
            self._submitted.add(run_id)
            logger.debug(f"[Scheduler] enqueued {run_id} from PG NOTIFY")
        except asyncio.QueueFull:
            logger.warning(f"[Scheduler] queue full, dropping {run_id}")

    async def submit_run(self, run_id: str) -> None:
        if run_id in self._canceled:
            logger.debug(f"[Scheduler] skipping cancelled run {run_id}")
            return
        if run_id in self._submitted:
            return

        self._submitted.add(run_id)

        try:
            self._queue.put_nowait(run_id)
        except asyncio.QueueFull:
            logger.warning(f"[Scheduler] queue full for {run_id}, will be picked up via DB scan")

        if self.settings.SCHEDULER_MODE == "distributed":
            await self._pg_notify(run_id)

    async def _pg_notify(self, run_id: str) -> None:
        try:
            import sqlalchemy as sa
            from agentmesh.shared.database.pool import get_async_engine

            engine = get_async_engine()
            payload = json.dumps({"run_id": run_id})
            stmt = sa.text(f"SELECT pg_notify('{self._channel}', :payload)")
            async with engine.connect() as conn:
                await conn.execute(stmt.bindparams(payload=payload))
        except Exception as e:
            logger.warning(f"[Scheduler] PG NOTIFY failed: {e}")

    async def pop_next_run(self) -> str | None:
        if not self._running:
            return None

        try:
            run_id = self._queue.get_nowait()
        except asyncio.QueueEmpty:
            run_id = await self._scan_db_for_queued()
            if run_id is None:
                return None

        self._submitted.discard(run_id)

        if run_id in self._canceled:
            self._canceled.discard(run_id)
            return None

        return run_id

    async def _scan_db_for_queued(self) -> str | None:
        try:
            from agentmesh.engines.langgraph_pg.application.deps import get_run_repository

            repo = get_run_repository()
            queued = await repo.list_queued_runs(limit=1)
            if queued:
                run_id = queued[0]["id"]
                if run_id not in self._submitted:
                    self._submitted.add(run_id)
                    return run_id
        except Exception as e:
            logger.warning(f"[Scheduler] DB scan failed: {e}")
        return None

    async def cancel(self, run_id: str) -> None:
        self._canceled.add(run_id)
        self._submitted.discard(run_id)
