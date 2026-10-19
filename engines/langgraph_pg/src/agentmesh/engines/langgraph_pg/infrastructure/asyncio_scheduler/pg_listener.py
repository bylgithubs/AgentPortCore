from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Callable


class PgNotifyListener:
    """PG LISTEN 连接管理 + 自动重连（指数退避）。"""

    def __init__(self, db_url: str, channel: str, on_notify: Callable[[str], None]):
        self.db_url = db_url
        self.channel = channel
        self.on_notify = on_notify
        self._task: asyncio.Task | None = None
        self._running = False
        self._conn = None

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._listen_loop())
        logger.info(f"PG Listener started on channel: {self.channel}")

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._conn:
            with contextlib.suppress(Exception):
                await self._conn.close()

    async def _listen_loop(self) -> None:
        import asyncpg

        pg_url = self.db_url.replace("+asyncpg", "")

        backoff = 1.0
        max_backoff = 30.0

        while self._running:
            try:
                self._conn = await asyncpg.connect(pg_url)
                await self._conn.add_listener(self.channel, self._handle)
                logger.info(f"PG Listener connected, waiting for notifications on '{self.channel}'...")

                while self._running and not self._conn.is_closed():
                    await asyncio.sleep(1)
                if self._running:
                    raise ConnectionError("PG connection closed")
            except Exception as e:
                if self._running:
                    logger.warning(f"PG Listener disconnected: {e}. Reconnecting in {backoff}s...")
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, max_backoff)

    def _handle(self, conn, pid, channel, payload) -> None:
        try:
            data = json.loads(payload)
            run_id = data.get("run_id") or payload
            if run_id:
                self.on_notify(str(run_id))
        except (json.JSONDecodeError, AttributeError):
            if payload:
                self.on_notify(str(payload))
