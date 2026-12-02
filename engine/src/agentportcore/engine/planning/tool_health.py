from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)

DEFAULT_HEALTH_CONFIG: dict[str, Any] = {
    "enabled": True,
    "check_interval_seconds": 60,
    "ping_timeout_seconds": 5,
    "unhealthy_threshold_failures": 3,
    "healthy_threshold_successes": 1,
    "degrade_on_unhealthy": True,
}


def _load_health_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_HEALTH_CONFIG)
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
                    "WHERE config_group = 'tool_health'"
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


class ToolHealthChecker:
    """工具健康检查服务 — 定期探测工具可用性, 不健康时触发熔断器降级.

    健康状态通过 Redis (key=tool:health:{tool_name}) 持久化,
    preflight 预检阶段读取健康状态标记不健康工具.
    """

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = config or _load_health_config()
        self._failure_counts: dict[str, int] = {}
        self._success_counts: dict[str, int] = {}
        self._health_status: dict[str, bool] = {}
        self._last_check: dict[str, float] = {}
        self._running = False
        self._task: asyncio.Task[Any] | None = None

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running or not self._config.get("enabled", True):
            return
        self._running = True
        self._task = asyncio.create_task(self._check_loop())
        logger.info("[ToolHealthChecker] started")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("[ToolHealthChecker] stopped")

    async def _check_loop(self) -> None:
        interval = float(self._config.get("check_interval_seconds", 60))
        while self._running:
            try:
                await self.check_all_tools()
            except Exception as exc:
                logger.error(f"[ToolHealthChecker] check loop error: {exc}")
            await asyncio.sleep(interval)

    async def check_all_tools(self) -> dict[str, bool]:
        """检查所有已注册工具的健康状态."""
        results: dict[str, bool] = {}
        try:
            from agentportcore.engine.interfaces.tool_registry import tool_registry

            tools = tool_registry.list_all()
        except Exception:
            tools = []

        for tool in tools:
            tool_id = getattr(tool, "tool_id", None) or getattr(tool, "name", None)
            if not tool_id:
                continue
            results[tool_id] = await self.check_tool(tool_id)
        return results

    async def check_tool(self, tool_id: str) -> bool:
        """检查单个工具健康状态."""
        timeout = float(self._config.get("ping_timeout_seconds", 5))
        try:
            from agentportcore.engine.interfaces.tool_registry import tool_registry

            tool = tool_registry.get(tool_id)
            if tool is None:
                self._record_failure(tool_id)
                return False

            callable_fn = tool_registry.get_callable(tool_id)
            if callable_fn is None:
                self._record_success(tool_id)
                return True

            if hasattr(tool, "health_check") and callable(tool.health_check):
                result = await asyncio.wait_for(tool.health_check(), timeout=timeout)
                healthy = bool(result)
            else:
                healthy = True

            if healthy:
                self._record_success(tool_id)
            else:
                self._record_failure(tool_id)
        except TimeoutError:
            self._record_failure(tool_id)
        except Exception as exc:
            logger.debug(f"[ToolHealthChecker] tool={tool_id} check error: {exc}")
            self._record_failure(tool_id)

        return self._health_status.get(tool_id, True)

    def _record_success(self, tool_id: str) -> None:
        self._success_counts[tool_id] = self._success_counts.get(tool_id, 0) + 1
        self._failure_counts[tool_id] = 0
        threshold = int(self._config.get("healthy_threshold_successes", 1))
        if self._success_counts[tool_id] >= threshold:
            self._health_status[tool_id] = True
            self._publish_health(tool_id, True)

    def _record_failure(self, tool_id: str) -> None:
        self._failure_counts[tool_id] = self._failure_counts.get(tool_id, 0) + 1
        self._success_counts[tool_id] = 0
        threshold = int(self._config.get("unhealthy_threshold_failures", 3))
        if self._failure_counts[tool_id] >= threshold:
            was_healthy = self._health_status.get(tool_id, True)
            self._health_status[tool_id] = False
            self._publish_health(tool_id, False)
            if was_healthy:
                failures = self._failure_counts[tool_id]
                logger.warning(f"[ToolHealthChecker] tool={tool_id} marked UNHEALTHY (failures={failures})")
                try:
                    from agentportcore.engine.infrastructure.observability.alert_service import (
                        AlertCategory,
                        AlertSeverity,
                        fire_and_forget_alert,
                    )

                    fire_and_forget_alert(
                        title=f"Tool unhealthy: {tool_id}",
                        message=f"tool_id={tool_id} marked unhealthy after {failures} consecutive failures",
                        category=AlertCategory.TOOL_UNHEALTHY,
                        severity=AlertSeverity.ERROR,
                        extra={"tool_id": tool_id, "failures": failures},
                    )
                except Exception:
                    pass

    def _publish_health(self, tool_id: str, healthy: bool) -> None:
        self._last_check[tool_id] = time.time()
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import get_redis

            async def _publish() -> None:
                client = await get_redis()
                if client is not None:
                    await client.set(
                        f"tool:health:{tool_id}",
                        "true" if healthy else "false",
                        ex=300,
                    )

            try:
                running_loop = asyncio.get_running_loop()
                if running_loop.is_running():
                    running_loop.create_task(_publish())
                else:
                    running_loop.run_until_complete(_publish())
            except RuntimeError:
                asyncio.run(_publish())
        except RuntimeError:
            pass
        except Exception:
            pass

    def get_health_status(self, tool_id: str) -> bool:
        return self._health_status.get(tool_id, True)

    def get_all_status(self) -> dict[str, bool]:
        return dict(self._health_status)

    def get_stats(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "total_tools": len(self._health_status),
            "unhealthy_count": sum(1 for v in self._health_status.values() if not v),
            "config": self._config,
        }


_checker_instance: ToolHealthChecker | None = None


def get_tool_health_checker() -> ToolHealthChecker:
    global _checker_instance
    if _checker_instance is None:
        _checker_instance = ToolHealthChecker()
    return _checker_instance


class ToolSchemaWatcher:
    """工具 schema 变更监听 — auto_refresh_schema_on_mismatch (实施方案 10.5).

    定期对比工具 registry 中工具的 schema 指纹, 发现变化时:
      1. 刷新缓存的工具 schema
      2. 标记受影响的 task_id
      3. 触发受影响任务局部重规划
    """

    def __init__(self) -> None:
        self._schema_fingerprints: dict[str, str] = {}
        self._affected_tasks: set[str] = set()

    def _fingerprint(self, tool: Any) -> str:
        import hashlib

        schema = getattr(tool, "args_schema", None) or getattr(tool, "description", "")
        return hashlib.md5(str(schema).encode("utf-8")).hexdigest()[:16]

    async def refresh_if_mismatch(self, task_id: str, tool_ids: list[str]) -> bool:
        """检查指定工具的 schema 是否变化, 若变化则刷新并标记 task.

        Returns:
            True 表示检测到 schema 变化且已刷新, 调用方应触发重规划.
        """
        changed = False
        try:
            from agentportcore.engine.interfaces.tool_registry import tool_registry

            for tool_id in tool_ids:
                tool = tool_registry.get(tool_id)
                if tool is None:
                    continue
                fp = self._fingerprint(tool)
                prev = self._schema_fingerprints.get(tool_id)
                if prev is not None and prev != fp:
                    changed = True
                    self._affected_tasks.add(task_id)
                    logger.warning(
                        f"[ToolSchemaWatcher] schema mismatch for tool={tool_id}, task={task_id} marked for replan"
                    )
                self._schema_fingerprints[tool_id] = fp
        except Exception as exc:
            logger.debug(f"[ToolSchemaWatcher] refresh error: {exc}")
        return changed

    def is_affected(self, task_id: str) -> bool:
        return task_id in self._affected_tasks

    def clear_affected(self, task_id: str) -> None:
        self._affected_tasks.discard(task_id)


_schema_watcher_instance: ToolSchemaWatcher | None = None


def get_schema_watcher() -> ToolSchemaWatcher:
    global _schema_watcher_instance
    if _schema_watcher_instance is None:
        _schema_watcher_instance = ToolSchemaWatcher()
    return _schema_watcher_instance


__all__ = [
    "DEFAULT_HEALTH_CONFIG",
    "ToolHealthChecker",
    "ToolSchemaWatcher",
    "get_schema_watcher",
    "get_tool_health_checker",
]
