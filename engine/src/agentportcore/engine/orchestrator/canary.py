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


_canary_instance: EnhancedOrchestratorCanary | None = None


def get_canary() -> EnhancedOrchestratorCanary:
    global _canary_instance
    if _canary_instance is None:
        _canary_instance = EnhancedOrchestratorCanary()
    return _canary_instance


__all__ = ["EnhancedOrchestratorCanary", "get_canary"]