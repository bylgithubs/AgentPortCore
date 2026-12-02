from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_POLICIES: dict[str, dict[str, Any]] = {
    "audit_logs": {"enabled": True, "max_age_days": 180, "table": "agentportcore.audit_logs"},
    "event_logs": {"enabled": True, "max_age_days": 90, "table": "agentportcore.event_logs"},
    "plan_memory": {"enabled": True, "max_age_days": 365, "table": "agentportcore.plan_memory"},
    "tool_execution_logs": {"enabled": True, "max_age_days": 30, "table": "agentportcore.tool_execution_logs"},
    "intermediate_results": {
        "enabled": True,
        "max_age_seconds": 3600,
        "table": "agentportcore.intermediate_results",
        "delete_on_task_complete": True,
    },
}


def _load_retention_policies() -> dict[str, dict[str, Any]]:
    policies = {k: dict(v) for k, v in DEFAULT_RETENTION_POLICIES.items()}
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
                    "WHERE config_group = 'data_retention'"
                )
                row = cur.fetchone()
                if row and row[0]:
                    for key, value in row[0].items():
                        if isinstance(value, dict):
                            if key in policies:
                                policies[key].update(value)
                            else:
                                policies[key] = value
        finally:
            conn.close()
    except Exception:
        pass
    return policies


async def data_retention_cleanup(policies: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """数据留存最小化清理 — 按 TTL 删除过期的审计/事件/执行日志.

    策略从 PG unified_runtime_config.data_retention 加载,
    每种数据类型可独立配置 max_age_days.

    Returns:
        {"cleaned_total": int, "by_policy": dict[str, int]}
    """
    pols = policies or _load_retention_policies()
    total_cleaned = 0
    by_policy: dict[str, int] = {}

    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            for policy_name, policy in pols.items():
                if not policy.get("enabled", True):
                    by_policy[policy_name] = 0
                    continue
                table = policy.get("table")
                max_age_days = float(policy.get("max_age_days", 90))
                max_age_seconds = policy.get("max_age_seconds")
                if max_age_seconds is not None:
                    cutoff = time.time() - float(max_age_seconds)
                else:
                    cutoff = time.time() - max_age_days * 86400
                if not table:
                    continue
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            f"DELETE FROM {table} WHERE created_at < to_timestamp(%s)",
                            (cutoff,),
                        )
                        cleaned = cur.rowcount or 0
                        by_policy[policy_name] = cleaned
                        total_cleaned += cleaned
                except Exception as exc:
                    logger.debug(f"[data_retention] skip {policy_name}: {exc}")
                    by_policy[policy_name] = 0
            conn.commit()
        except Exception as exc:
            conn.rollback()
            logger.error(f"[data_retention] cleanup failed: {exc}")
            return {"cleaned_total": 0, "by_policy": by_policy, "error": str(exc)}
        finally:
            conn.close()
    except Exception as exc:
        logger.warning(f"[data_retention] postgres unavailable: {exc}")
        return {"cleaned_total": 0, "by_policy": by_policy, "error": str(exc)}

    logger.info(f"[data_retention] cleaned {total_cleaned} rows total")
    return {"cleaned_total": total_cleaned, "by_policy": by_policy}


async def _data_retention_loop(interval_seconds: float) -> None:
    while True:
        try:
            await data_retention_cleanup()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(f"[data_retention] loop error: {exc}")
        await asyncio.sleep(interval_seconds)


async def start_janitor_loop(*, interval_seconds: float = 3600.0) -> asyncio.Task:
    """启动数据留存清理后台循环.

    Args:
        interval_seconds: 清理间隔, 默认 3600s (1小时).

    Returns:
        asyncio.Task 对象, 调用方需持有引用避免 GC.
    """
    task = asyncio.create_task(_data_retention_loop(interval_seconds))
    logger.info(f"[data_retention] janitor loop started (interval={interval_seconds}s)")
    return task


async def stop_janitor_loop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    logger.info("[data_retention] janitor loop stopped")


__all__ = ["DEFAULT_RETENTION_POLICIES", "data_retention_cleanup", "start_janitor_loop", "stop_janitor_loop"]
