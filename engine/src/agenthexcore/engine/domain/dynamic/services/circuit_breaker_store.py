"""CircuitBreaker 分布式状态持久化 — Redis fallback。

当 Redis 不可用时自动降级为纯内存模式 (InterventionPortImpl 原有行为)。
Redis key 格式:
  cb:failures:{level}       → int 连续失败计数
  cb:open_until:{level}     → float Unix 时间戳（熔断打开截止）
  cb:probes_open:{level}    → bool 半开探测放行状态
"""

from __future__ import annotations

import json
import time
from typing import Any, Optional


class CircuitBreakerStateStore:
    """CircuitBreaker 状态存储抽象 — 支持 Redis + 内存双模式。"""

    def __init__(self, redis_url: Optional[str] = None, prefix: str = "cb") -> None:
        self._prefix = prefix
        self._redis = None
        self._fallback: dict[str, dict[str, Any]] = {}
        if redis_url:
            try:
                import redis

                self._redis = redis.Redis.from_url(redis_url, decode_responses=True)
                self._redis.ping()
            except Exception:
                self._redis = None

    @property
    def is_redis_available(self) -> bool:
        return self._redis is not None

    def _key(self, level: str, field: str) -> str:
        return f"{self._prefix}:{field}:{level}"

    def get_failures(self, level: str) -> int:
        if self._redis:
            raw = self._redis.get(self._key(level, "failures"))
            return int(raw) if raw else 0
        return self._fallback.get(level, {}).get("failures", 0)

    def inc_failures(self, level: str, threshold: int = 3) -> int:
        new_val = self.get_failures(level) + 1
        if self._redis:
            self._redis.set(self._key(level, "failures"), str(new_val))
        else:
            self._fallback.setdefault(level, {})["failures"] = new_val
        return new_val

    def set_open_until(self, level: str, timestamp: float) -> None:
        if self._redis:
            self._redis.set(self._key(level, "open_until"), str(timestamp))
        else:
            self._fallback.setdefault(level, {})["open_until"] = timestamp

    def get_open_until(self, level: str) -> float:
        if self._redis:
            raw = self._redis.get(self._key(level, "open_until"))
            return float(raw) if raw else 0.0
        return self._fallback.get(level, {}).get("open_until", 0.0)

    def set_probes_open(self, level: str, open_state: bool) -> None:
        if self._redis:
            self._redis.set(self._key(level, "probes_open"), "1" if open_state else "0")
        else:
            self._fallback.setdefault(level, {})["probes_open"] = open_state

    def get_probes_open(self, level: str) -> bool:
        if self._redis:
            raw = self._redis.get(self._key(level, "probes_open"))
            return raw == "1"
        return self._fallback.get(level, {}).get("probes_open", False)

    def reset(self, level: str) -> None:
        if self._redis:
            self._redis.delete(
                self._key(level, "failures"),
                self._key(level, "open_until"),
                self._key(level, "probes_open"),
            )
        else:
            self._fallback.pop(level, None)

    def get_snapshot(self, level: str) -> dict[str, Any]:
        return {
            "failures": self.get_failures(level),
            "open_until": self.get_open_until(level),
            "probes_open": self.get_probes_open(level),
            "backend": "redis" if self._redis else "memory",
        }