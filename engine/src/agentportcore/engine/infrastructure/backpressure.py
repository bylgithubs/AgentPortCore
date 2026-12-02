from __future__ import annotations

import resource
import threading
from typing import Any

from loguru import logger


class BackpressureController:
    """背压控制器 (实施方案 10.5).

    策略:
      - 并发队列满 (in_flight >= max_concurrent): 拒绝新请求, 返回 429
      - 内存超阈值 (rss_percent >= memory_threshold): 降级只接 L1/L2 任务, 拒绝 L3/L4
      - 健康检查: 实时获取当前 RSS 和并发数
    """

    def __init__(
        self,
        max_concurrent: int = 100,
        memory_threshold_percent: float = 85.0,
        max_memory_mb: int = 0,
    ) -> None:
        self.max_concurrent = max_concurrent
        self.memory_threshold_percent = memory_threshold_percent
        self.max_memory_mb = max_memory_mb
        self._in_flight = 0
        self._lock = threading.Lock()

    def acquire(self, task_level: str = "L1") -> tuple[bool, str]:
        """尝试获取执行槽位.

        Returns:
            (allowed, reason) — allowed=False 时 reason 说明拒绝原因.
        """
        with self._lock:
            if self._in_flight >= self.max_concurrent:
                return False, "queue_full"
            mem_over = self._is_memory_over_threshold()
            if mem_over and task_level in ("L3", "L4"):
                return False, "memory_pressure_degrade_l3_l4"
            self._in_flight += 1
            return True, ""

    def release(self) -> None:
        with self._lock:
            if self._in_flight > 0:
                self._in_flight -= 1

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            rss_mb = self._get_rss_mb()
            return {
                "in_flight": self._in_flight,
                "max_concurrent": self.max_concurrent,
                "queue_utilization": (self._in_flight / self.max_concurrent) if self.max_concurrent else 0.0,
                "rss_mb": rss_mb,
                "memory_threshold_percent": self.memory_threshold_percent,
                "memory_over_threshold": self._is_memory_over_threshold(),
            }

    def _get_rss_mb(self) -> float:
        try:
            usage = resource.getrusage(resource.RUSAGE_SELF)
            rss_kb = usage.ru_maxrss
            if rss_kb < 0:
                return 0.0
            return rss_kb / 1024.0
        except Exception:
            return 0.0

    def _is_memory_over_threshold(self) -> bool:
        if self.max_memory_mb > 0:
            return self._get_rss_mb() >= self.max_memory_mb
        return self._get_rss_mb_percent() >= self.memory_threshold_percent

    def _get_rss_mb_percent(self) -> float:
        try:
            import os
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 * 1024)
            if total <= 0:
                return 0.0
            return (self._get_rss_mb() / total) * 100.0
        except Exception:
            return 0.0


_backpressure_instance: BackpressureController | None = None


def get_backpressure() -> BackpressureController:
    global _backpressure_instance
    if _backpressure_instance is None:
        _backpressure_instance = BackpressureController()
    return _backpressure_instance


def configure_backpressure(**kwargs: Any) -> BackpressureController:
    global _backpressure_instance
    _backpressure_instance = BackpressureController(**kwargs)
    logger.info(f"[backpressure] configured: {kwargs}")
    return _backpressure_instance


__all__ = ["BackpressureController", "configure_backpressure", "get_backpressure"]
