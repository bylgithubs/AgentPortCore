from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class PgRedisRelay:
    """PG→Redis Pub/Sub Relay (实施方案5.0).

    整个系统只有1个asyncpg LISTEN连接 (给Redis relay),
    Worker不直接连PG做LISTEN, 只连已有的Redis做SUBSCRIBE.

    PG LISTEN/NOTIFY 事件 → Relay进程转发 → Redis Pub/Sub → Worker本地L1缓存失效

    零新增依赖: Redis已是5层缓存基础设施
    PG只维护1个LISTEN连接, Worker零PG LISTEN连接
    配置变更传播 ≤1s
    """

    PG_CHANNELS = ["config_change", "relay_heartbeat", "plan_memory_updated", "swarm_config_changed"]
    REDIS_PUB_CHANNEL = "config_change"

    def __init__(self, pg_dsn: str, redis_url: str) -> None:
        self.pg_dsn = pg_dsn
        self.redis_url = redis_url
        self._pg_conn = None
        self._redis = None
        self._running = False

    async def start(self) -> None:
        self._running = True
        self._pg_conn = await self._connect_pg()
        self._redis = await self._connect_redis()

        for channel in self.PG_CHANNELS:
            await self._pg_conn.add_listener(channel, self._on_pg_notify)
            logger.info(f"[PgRedisRelay] LISTEN on PG channel: {channel} ✅")

        await self._redis.ping()
        logger.info("[PgRedisRelay] Relay started: PG → Redis Pub/Sub forwarding ✅")

    async def stop(self) -> None:
        self._running = False
        if self._pg_conn is not None:
            try:
                await self._pg_conn.close()
            except Exception:
                pass
            self._pg_conn = None
        if self._redis is not None:
            try:
                await self._redis.close()
            except Exception:
                pass
            self._redis = None
        logger.info("[PgRedisRelay] stopped")

    async def _connect_pg(self):
        import asyncpg

        conn = await asyncpg.connect(self.pg_dsn)
        app_key = os.environ.get("PG_APP_KEY", "")
        tenant_id = os.environ.get("PG_APP_TENANT_ID", "global")
        await conn.execute(
            f"SET app.key = '{app_key}'; "
            f"SET app.tenant_id = '{tenant_id}';"
        )
        return conn

    async def _connect_redis(self):
        import redis.asyncio as redis_async

        return redis_async.from_url(self.redis_url)

    async def _on_pg_notify(self, conn, pid: int, channel: str, payload: str) -> None:
        try:
            data = json.loads(payload) if payload else {}
            data["_pg_channel"] = channel
            data["_pg_pid"] = pid
            data["_ts"] = asyncio.get_event_loop().time()
            await self._redis.publish(self.REDIS_PUB_CHANNEL, json.dumps(data))
            logger.debug(f"[PgRedisRelay] {channel} → Redis Pub/Sub ({payload[:80] if payload else 'empty'})")
        except Exception as exc:
            logger.error(f"[PgRedisRelay] error forwarding {channel}: {exc}")

    async def health_check(self) -> bool:
        try:
            if self._redis is not None:
                await self._redis.ping()
            return True
        except Exception:
            logger.warning("[PgRedisRelay] Redis ping failed")
            return False


class WorkerCacheInvalidator:
    """Worker端: 订阅Redis Pub/Sub → 本地L1缓存失效."""

    def __init__(self, config_loader: Any, redis_url: str | None = None) -> None:
        self.config_loader = config_loader
        self.redis_url = redis_url
        self._pubsub_task: asyncio.Task | None = None

    async def start(self) -> None:
        if self.config_loader is not None and hasattr(self.config_loader, "start_pubsub_listener"):
            try:
                await self.config_loader.start_pubsub_listener()
            except Exception as exc:
                logger.warning(f"[WorkerCacheInvalidator] start failed: {exc}")

    async def stop(self) -> None:
        if self._pubsub_task is not None and not self._pubsub_task.done():
            self._pubsub_task.cancel()
            try:
                await self._pubsub_task
            except asyncio.CancelledError:
                pass
