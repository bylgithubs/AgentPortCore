from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


def _schema_hash(schema: Any) -> str:
    """计算 schema 的稳定哈希 (忽略字段顺序)."""
    import json

    def _sort(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _sort(obj[k]) for k in sorted(obj.keys())}
        if isinstance(obj, list):
            return sorted((_sort(x) for x in obj), key=lambda x: json.dumps(x, default=str))
        return obj

    payload = json.dumps(_sort(schema), ensure_ascii=False, default=str, sort_keys=True)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


class ToolSchemaWatcher:
    """工具 schema 演化监听 — 自动检测 schema 变化并触发受影响任务重规划.

    工作原理:
      1. 定期拉取已注册工具的 schema
      2. 与上一次哈希比对, 检测变化
      3. 变化时记录到 PG tool_schema_evolution 表
      4. 标记受影响的运行中任务, 触发重规划
    """

    DEFAULT_CONFIG: dict[str, Any] = {
        "enabled": True,
        "scan_interval_seconds": 300,
        "auto_trigger_replan": True,
    }

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = config or self.DEFAULT_CONFIG
        self._schema_hashes: dict[str, str] = {}
        self._last_scan: float = 0.0
        self._changes: list[dict[str, Any]] = []

    def scan_once(self) -> list[dict[str, Any]]:
        """扫描一次工具 schema, 返回变化列表."""
        if not self._config.get("enabled", True):
            return []

        changes: list[dict[str, Any]] = []
        try:
            from agentportcore.engine.interfaces.tool_registry import tool_registry

            tools = tool_registry.list_all()
        except Exception as exc:
            logger.debug(f"[ToolSchemaWatcher] tool_registry unavailable: {exc}")
            return changes

        for tool in tools:
            tool_id = getattr(tool, "tool_id", None) or getattr(tool, "name", None)
            if not tool_id:
                continue
            schema = getattr(tool, "schema", None) or getattr(tool, "parameters", None)
            if schema is None:
                continue
            current_hash = _schema_hash(schema)
            prev_hash = self._schema_hashes.get(tool_id)
            if prev_hash is not None and prev_hash != current_hash:
                change = {
                    "tool_id": tool_id,
                    "old_hash": prev_hash,
                    "new_hash": current_hash,
                    "changed_at": time.time(),
                }
                changes.append(change)
                self._changes.append(change)
                logger.warning(f"[ToolSchemaWatcher] schema changed: {tool_id}")
            self._schema_hashes[tool_id] = current_hash

        self._last_scan = time.time()

        if changes and self._config.get("auto_trigger_replan", True):
            self._trigger_replan_for_affected(changes)

        return changes

    def _trigger_replan_for_affected(self, changes: list[dict[str, Any]]) -> None:
        """对受影响的运行中任务触发重规划."""
        affected_tools = {c["tool_id"] for c in changes}
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import redis_client

            if redis_client is None:
                return
            for tool_id in affected_tools:
                try:
                    redis_client.publish(
                        "tool_schema_changes",
                        tool_id,
                    )
                except Exception:
                    pass
        except Exception as exc:
            logger.debug(f"[ToolSchemaWatcher] publish failed: {exc}")

    def get_recent_changes(self, since_seconds: float = 3600) -> list[dict[str, Any]]:
        cutoff = time.time() - since_seconds
        return [c for c in self._changes if c.get("changed_at", 0) >= cutoff]

    def get_stats(self) -> dict[str, Any]:
        return {
            "enabled": self._config.get("enabled", True),
            "monitored_tools": len(self._schema_hashes),
            "total_changes": len(self._changes),
            "last_scan": self._last_scan,
        }


_watcher_instance: ToolSchemaWatcher | None = None


def get_schema_watcher() -> ToolSchemaWatcher:
    global _watcher_instance
    if _watcher_instance is None:
        _watcher_instance = ToolSchemaWatcher()
    return _watcher_instance


__all__ = ["ToolSchemaWatcher", "_schema_hash", "get_schema_watcher"]
