"""config_hotloader — 转发层 (实施方案 ConfigDomainLoaderV5 统一入口).

⚠️ DEPRECATED: 此文件保留仅为向后兼容.
   所有配置加载 + 热重载 + Pub/Sub 监听 统一由
   `agentportcore.engine.config_loader.ConfigDomainLoaderV5` 接管.

   原始 swarm_v20 专用 LISTEN/NOTIFY 已废弃.
   实施方案统一 PG LISTEN/NOTIFY → Redis Pub/Sub → Worker L1缓存失效 (PgRedisRelay).
"""

from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger


PG_NOTIFY_CHANNEL = "swarm_v20_config_changed"
REDIS_CHANNEL = "swarm_v20:config_reload"


async def start_pg_hotloader(database_url: str | None = None) -> asyncio.Task | None:
    """启动热重载 — 转发到 ConfigDomainLoaderV5.

    不再直接 LISTEN PG (由 PgRedisRelay 统一处理).
    仅负责初始化全局 ConfigDomainLoaderV5 实例.
    """
    try:
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5

        cl = ConfigDomainLoaderV5()
        await cl.load_all()
        logger.info("[swarm_hotloader] → forwarding to ConfigDomainLoaderV5 ✅")

        async def _keepalive() -> None:
            try:
                await cl.start_pubsub_listener()
            except Exception:
                pass
            while True:
                await asyncio.sleep(300)

        return asyncio.create_task(_keepalive())
    except ImportError as exc:
        logger.warning(f"[swarm_hotloader] ConfigDomainLoaderV5 not available: {exc}")
        return None


async def trigger_pg_notify(database_url: str | None, table: str, operation: str, row_id: str | None = None) -> None:
    """手动触发 notify — 已废弃.

    新架构使用 unified_runtime_config trigger 自动 pg_notify('config_change', ...)
    不再需要手动调用.
    """
    logger.debug(f"[swarm_hotloader.trigger_pg_notify] deprecated op={operation} table={table} — unified_runtime_config triggers handle this")


def build_pg_trigger_sql() -> str:
    """返回空字符串 — 已废弃.

    新架构使用 trigger_config_change() 函数监听 unified_config / unified_runtime_config.
    """
    return ""