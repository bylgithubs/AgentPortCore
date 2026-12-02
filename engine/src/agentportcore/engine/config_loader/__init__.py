from __future__ import annotations

import asyncio
from typing import Any

from agentportcore.engine.config_loader.agent_factory import AgentFactory
from agentportcore.engine.config_loader.loader import (
    ConfigDomainLoader,
    ConfigDomainLoaderV5,
    LoaderConfig,
)
from agentportcore.engine.config_loader.pg_redis_relay import (
    PgRedisRelay,
    WorkerCacheInvalidator,
)
from agentportcore.engine.config_loader.plan_learning import PlanLearningMiddleware
from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
from loguru import logger


async def start_pg_hotloader(database_url: str | None = None) -> asyncio.Task[Any] | None:
    """启动 ConfigDomainLoaderV5 热重载 — 初始化全局实例 + Redis Pub/Sub 监听.

    实施方案统一入口: 不再直接 LISTEN PG (由 PgRedisRelay 统一处理),
    仅负责初始化全局 ConfigDomainLoaderV5 实例并启动 Redis Pub/Sub 订阅.
    """
    try:
        cl = ConfigDomainLoaderV5()
        await cl.load_all()
        logger.info("[ConfigLoader] start_pg_hotloader: ConfigDomainLoaderV5 init ✅")

        async def _keepalive() -> None:
            try:
                await cl.start_pubsub_listener()
            except Exception:
                pass
            while True:
                await asyncio.sleep(300)

        return asyncio.create_task(_keepalive())
    except ImportError as exc:
        logger.warning(f"[ConfigLoader] start_pg_hotloader failed: {exc}")
        return None


async def trigger_pg_notify(
    database_url: str | None = None,
    table: str | None = None,
    operation: str | None = None,
    row_id: str | None = None,
) -> None:
    """手动触发配置缓存失效 — 调用 ConfigDomainLoaderV5.invalidate().

    新架构使用 unified_runtime_config trigger 自动 pg_notify('config_change', ...).
    本函数仅在手动场景下需要: 直接使 Worker L1 缓存失效.
    """
    try:
        cl = ConfigDomainLoaderV5()
        cl.invalidate()
        logger.debug("[ConfigLoader] trigger_pg_notify: L1 cache invalidated")
    except Exception as exc:
        logger.debug(f"[ConfigLoader] trigger_pg_notify skipped: {exc}")


__all__ = [
    "AgentFactory",
    "ConfigDomainLoader",
    "ConfigDomainLoaderV5",
    "LoaderConfig",
    "PgRedisRelay",
    "PlanLearningMiddleware",
    "PlanMemoryRetriever",
    "WorkerCacheInvalidator",
    "start_pg_hotloader",
    "trigger_pg_notify",
]
