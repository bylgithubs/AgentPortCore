from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_CONFIG: dict[str, Any] = {
    "enabled": True,
    "max_age_seconds": 7 * 24 * 3600,
    "max_count_per_thread": 100,
    "cleanup_interval_seconds": 3600,
}


def _load_retention_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_RETENTION_CONFIG)
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'checkpoint_retention'"
                )
                row = cur.fetchone()
                if row and row[0]:
                    for key, value in row[0].items():
                        if isinstance(value, dict):
                            cfg.update(value)
                        else:
                            cfg[key] = value
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


async def checkpoint_retention_cleanup(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """checkpoint TTL 清理 — 删除过期与超限的 checkpoint 记录.

    清理规则 (从 PG unified_runtime_config.checkpoint_retention 加载):
      - max_age_seconds: 单条 checkpoint 最大存活时间 (默认 7 天)
      - max_count_per_thread: 单线程最大 checkpoint 数量 (默认 100, 超限删最旧)
      - cleanup_interval_seconds: 清理间隔 (默认 1 小时, 用于频率控制)

    Returns:
        {"cleaned": int, "reason": str}
    """
    cfg = config or _load_retention_config()
    if cfg.get("enabled", True) is False:
        return {"cleaned": 0, "reason": "retention_disabled"}

    max_age = float(cfg.get("max_age_seconds", 7 * 24 * 3600))
    max_count = int(cfg.get("max_count_per_thread", 100))
    cleaned = 0

    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            cutoff = time.time() - max_age
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM agentportcore.checkpoints WHERE created_at < to_timestamp(%s)",
                    (cutoff,),
                )
                cleaned += cur.rowcount or 0

                cur.execute(
                    """
                    DELETE FROM agentportcore.checkpoints c
                    USING (
                        SELECT thread_id, checkpoint_id
                        FROM (
                            SELECT thread_id, checkpoint_id,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY thread_id ORDER BY created_at DESC
                                   ) AS rn
                            FROM agentportcore.checkpoints
                        ) ranked
                        WHERE rn > %s
                    ) to_delete
                    WHERE c.thread_id = to_delete.thread_id
                      AND c.checkpoint_id = to_delete.checkpoint_id
                    """,
                    (max_count,),
                )
                cleaned += cur.rowcount or 0
            conn.commit()
            logger.info(f"[checkpoint_retention] cleaned {cleaned} checkpoints")
        except Exception as exc:
            conn.rollback()
            logger.error(f"[checkpoint_retention] cleanup failed: {exc}")
            return {"cleaned": 0, "reason": f"error: {exc}"}
        finally:
            conn.close()
    except Exception as exc:
        logger.warning(f"[checkpoint_retention] postgres unavailable, skipping: {exc}")
        return {"cleaned": 0, "reason": f"pg_unavailable: {exc}"}

    return {"cleaned": cleaned, "reason": "ok"}


async def _checkpoint_retention_loop(interval_seconds: float) -> None:
    while True:
        try:
            await checkpoint_retention_cleanup()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(f"[checkpoint_retention] loop error: {exc}")
        await asyncio.sleep(interval_seconds)


async def start_janitor_loop(
    *, interval_seconds: float | None = None
) -> asyncio.Task:
    """启动 checkpoint 留存清理后台循环.

    Args:
        interval_seconds: 清理间隔, None 则从配置读取 (默认 3600s).

    Returns:
        asyncio.Task 对象, 调用方需持有引用避免 GC.
    """
    cfg = _load_retention_config()
    interval = interval_seconds or float(cfg.get("cleanup_interval_seconds", 3600))
    task = asyncio.create_task(_checkpoint_retention_loop(interval))
    logger.info(f"[checkpoint_retention] janitor loop started (interval={interval}s)")
    return task


async def stop_janitor_loop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    logger.info("[checkpoint_retention] janitor loop stopped")


__all__ = ["DEFAULT_RETENTION_CONFIG", "checkpoint_retention_cleanup", "start_janitor_loop", "stop_janitor_loop"]