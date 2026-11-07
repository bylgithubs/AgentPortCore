from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class EnhancedOrchestratorCanary:
    """EnhancedOrchestrator 灰度路由 + 自动回滚 (实施方案 生产就绪).

    模式:
      - off: 始终走 UnifiedOrchestrator
      - shadow: 双轨对比 (Enhanced 运行但结果不返回, 仅记录)
      - canary: 按百分比灰度 (thread_id hash)
      - on: 全量 EnhancedOrchestrator

    自动回滚:
      - 滑动窗口统计错误率
      - 错误率 > threshold 时强制回滚到 UnifiedOrchestrator
      - 回滚后冷却 60s 再尝试
    """

    WINDOW_SECONDS = 300
    ROLLBACK_COOLDOWN = 60

    def __init__(self) -> None:
        self._error_window: list[tuple[float, bool]] = []
        self._rolled_back_until: float = 0.0

    def should_use_enhanced(self, thread_id: str, mode: str, canary_percent: int) -> bool:
        if mode == "off":
            return False
        if mode == "on":
            return not self._is_rollback_active()
        if mode == "shadow":
            return False
        if mode == "canary":
            if self._is_rollback_active():
                return False
            return self._hash_percent(thread_id) < canary_percent
        return False

    def record_result(self, success: bool) -> None:
        now = time.monotonic()
        self._error_window.append((now, success))
        cutoff = now - self.WINDOW_SECONDS
        self._error_window = [(t, s) for t, s in self._error_window if t >= cutoff]

        if not self._error_window:
            return
        error_rate = sum(1 for _, s in self._error_window if not s) / len(self._error_window)
        if error_rate > 0.1 and len(self._error_window) >= 10:
            logger.warning(f"[Canary] error_rate={error_rate:.2%} > 10%, triggering rollback")
            self._rolled_back_until = now + self.ROLLBACK_COOLDOWN

    def get_stats(self) -> dict[str, Any]:
        total = len(self._error_window)
        errors = sum(1 for _, s in self._error_window if not s)
        return {
            "total": total,
            "errors": errors,
            "error_rate": (errors / total) if total > 0 else 0.0,
            "rollback_active": self._is_rollback_active(),
            "rollback_remaining": max(0.0, self._rolled_back_until - time.monotonic()),
        }

    def _is_rollback_active(self) -> bool:
        return time.monotonic() < self._rolled_back_until

    @staticmethod
    def _hash_percent(text: str) -> int:
        h = hashlib.md5(text.encode("utf-8")).hexdigest()
        return int(h[:8], 16) % 100


class AgentVersionCanary:
    """Agent 版本灰度路由 + 自动回滚 (实施方案 10.8 Agent版本灰度).

    每个 Agent 可配置多个版本 (stable / canary), 按 thread_id hash 决定使用版本.
    错误率超阈值自动回滚到 stable 版本.

    配置结构 (PG unified_runtime_config.agent_canary):
    {
      "agents": {
        "chatbot": {
          "stable_version": "v1",
          "canary_version": "v2",
          "canary_percent": 10,
          "error_rate_threshold": 0.1
        }
      }
    }
    """

    WINDOW_SECONDS = 300
    ROLLBACK_COOLDOWN = 60

    def __init__(self) -> None:
        self._error_windows: dict[str, list[tuple[float, bool]]] = {}
        self._rolled_back_until: dict[str, float] = {}

    def select_version(
        self,
        agent_slug: str,
        thread_id: str,
        config: dict[str, Any],
    ) -> str:
        """为指定 Agent 选择版本.

        Args:
            agent_slug: Agent 标识
            thread_id: 用于 hash 灰度
            config: agent_canary 配置

        Returns:
            版本标识 (stable_version 或 canary_version)
        """
        agent_cfg = (config.get("agents", {}) or {}).get(agent_slug, {})
        if not agent_cfg:
            return "stable"

        stable = agent_cfg.get("stable_version", "stable")
        canary = agent_cfg.get("canary_version")
        percent = int(agent_cfg.get("canary_percent", 0))

        if not canary or percent <= 0:
            return stable

        if self._is_rollback_active(agent_slug):
            return stable

        if self._hash_percent(thread_id) < percent:
            return canary
        return stable

    def record_result(self, agent_slug: str, version: str, success: bool) -> None:
        """记录 Agent 版本执行结果, 触发自动回滚检测."""
        now = time.monotonic()
        window = self._error_windows.setdefault(agent_slug, [])
        window.append((now, success))
        cutoff = now - self.WINDOW_SECONDS
        self._error_windows[agent_slug] = [(t, s) for t, s in window if t >= cutoff]

        window = self._error_windows[agent_slug]
        if not window:
            return

        error_rate = sum(1 for _, s in window if not s) / len(window)
        threshold = 0.1
        if error_rate > threshold and len(window) >= 10:
            logger.warning(
                f"[AgentCanary] agent={agent_slug} version={version} "
                f"error_rate={error_rate:.2%} > {threshold:.0%}, rolling back to stable"
            )
            self._rolled_back_until[agent_slug] = now + self.ROLLBACK_COOLDOWN

    def get_stats(self, agent_slug: str | None = None) -> dict[str, Any]:
        if agent_slug:
            window = self._error_windows.get(agent_slug, [])
            total = len(window)
            errors = sum(1 for _, s in window if not s)
            return {
                "agent": agent_slug,
                "total": total,
                "errors": errors,
                "error_rate": (errors / total) if total > 0 else 0.0,
                "rollback_active": self._is_rollback_active(agent_slug),
            }
        return {
            slug: {
                "total": len(w),
                "errors": sum(1 for _, s in w if not s),
                "error_rate": (sum(1 for _, s in w if not s) / len(w)) if w else 0.0,
            }
            for slug, w in self._error_windows.items()
        }

    def _is_rollback_active(self, agent_slug: str) -> bool:
        return time.monotonic() < self._rolled_back_until.get(agent_slug, 0.0)

    @staticmethod
    def _hash_percent(text: str) -> int:
        h = hashlib.md5(text.encode("utf-8")).hexdigest()
        return int(h[:8], 16) % 100


_agent_canary_instance: AgentVersionCanary | None = None


def get_agent_version_canary() -> AgentVersionCanary:
    global _agent_canary_instance
    if _agent_canary_instance is None:
        _agent_canary_instance = AgentVersionCanary()
    return _agent_canary_instance


class CanaryDataIsolation:
    """灰度数据隔离 — canary 流量使用独立 schema/store 命名空间/checkpoint 前缀.

    防泄漏策略 (no_production_data_leak):
      - canary 写入的 schema/key 带 canary_ 前缀
      - 禁止 canary 流量写入生产表 (校验 namespace)
      - 灰度结束后可一键清理 canary 数据
    """

    CANARY_PREFIX = "canary_"

    def __init__(self, enabled: bool = True) -> None:
        self._enabled = enabled

    def get_namespace(self, thread_id: str, is_canary: bool) -> str:
        if is_canary and self._enabled:
            return f"{self.CANARY_PREFIX}{thread_id}"
        return thread_id

    def get_checkpoint_prefix(self, is_canary: bool) -> str:
        return self.CANARY_PREFIX if is_canary and self._enabled else ""

    def assert_no_production_leak(self, namespace: str, is_canary: bool) -> bool:
        """校验 canary 流量未写入生产命名空间."""
        if is_canary and self._enabled:
            if not namespace.startswith(self.CANARY_PREFIX):
                logger.error(
                    f"[CanaryDataIsolation] LEAK DETECTED: canary traffic wrote to production namespace={namespace}"
                )
                return False
        return True


_canary_instance: EnhancedOrchestratorCanary | None = None
_canary_data_isolation: CanaryDataIsolation | None = None


def get_canary() -> EnhancedOrchestratorCanary:
    global _canary_instance
    if _canary_instance is None:
        _canary_instance = EnhancedOrchestratorCanary()
    return _canary_instance


def get_canary_data_isolation() -> CanaryDataIsolation:
    global _canary_data_isolation
    if _canary_data_isolation is None:
        _canary_data_isolation = CanaryDataIsolation()
    return _canary_data_isolation


__all__ = ["EnhancedOrchestratorCanary", "CanaryDataIsolation", "get_canary", "get_canary_data_isolation"]