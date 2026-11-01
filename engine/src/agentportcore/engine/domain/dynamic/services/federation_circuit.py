from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import defaultdict
from enum import Enum
from typing import Any


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class TokenBucket:
    """简单线程安全 TokenBucket — per-engine Federation 限流."""

    def __init__(self, capacity: float, refill_rate: float) -> None:
        self._capacity = capacity
        self._tokens = capacity
        self._refill_rate = refill_rate
        self._lock = threading.Lock()
        self._last = time.monotonic()

    def try_consume(self, amount: float = 1.0) -> bool:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last
            self._tokens = min(self._capacity, self._tokens + elapsed * self._refill_rate)
            self._last = now
            if self._tokens >= amount:
                self._tokens -= amount
                return True
            return False


class PerEngineCircuitBreaker:
    """Phase 10: 跨引擎 Federation per-engine 熔断器.

    按 engine_id 独立维护:
    - failure_count 连续失败计数
    - state CLOSED / OPEN / HALF_OPEN
    - OPEN 超时后进入 HALF_OPEN, 探测请求成功 → CLOSED, 失败 → OPEN
    - 与 TokenBucket 配合: 熔断恢复前仍有令牌, 但请求被 CB 拦截
    """

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        recovery_timeout_s: float = 30.0,
        half_open_max_requests: int = 3,
        bucket_capacity: float = 100.0,
        bucket_refill_rate: float = 20.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self._threshold = failure_threshold
        self._recovery_timeout = recovery_timeout_s
        self._half_open_max = half_open_max_requests
        self._states: dict[str, CircuitState] = defaultdict(lambda: CircuitState.CLOSED)
        self._failures: dict[str, int] = defaultdict(int)
        self._open_until: dict[str, float] = {}
        self._half_open_count: dict[str, int] = defaultdict(int)
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()
        self._logger = logger or logging.getLogger(__name__)
        self._bc = None
        try:
            from agentportcore.engine.config.settings import get_settings
            s = get_settings()
            self._bc = s.enable_federation_circuit_breaker
            self._thresh = s.federation_failure_threshold
        except Exception:
            self._bc = True
            self._thresh = failure_threshold

    def _get_or_create_bucket(self, engine_id: str) -> TokenBucket:
        if engine_id not in self._buckets:
            self._buckets[engine_id] = TokenBucket(self._threshold * 2, self._threshold * 0.5)
        return self._buckets[engine_id]

    def allow(self, engine_id: str) -> bool:
        if not self._bc:
            return True
        with self._lock:
            state = self._states[engine_id]
            if state == CircuitState.OPEN:
                if time.monotonic() < self._open_until.get(engine_id, 0):
                    return False
                self._states[engine_id] = CircuitState.HALF_OPEN
                self._half_open_count[engine_id] = 0
                state = CircuitState.HALF_OPEN

            if state == CircuitState.HALF_OPEN:
                if self._half_open_count[engine_id] >= self._half_open_max:
                    return False
                self._half_open_count[engine_id] += 1
                return True

            # CLOSED
            bucket = self._get_or_create_bucket(engine_id)
            return bucket.try_consume()

    def consume_token(self, engine_id: str, tokens: int = 1) -> bool:
        bucket = self._get_or_create_bucket(engine_id)
        return bucket.try_consume(tokens)

    def record_success(self, engine_id: str) -> None:
        with self._lock:
            self._failures[engine_id] = 0
            if self._states[engine_id] == CircuitState.HALF_OPEN:
                self._states[engine_id] = CircuitState.CLOSED
                self._logger.info("CB engine=%s HALF_OPEN → CLOSED", engine_id)

    def record_failure(self, engine_id: str) -> None:
        with self._lock:
            self._failures[engine_id] += 1
            cnt = self._failures[engine_id]
            cur_state = self._states[engine_id]
            if cur_state == CircuitState.CLOSED and cnt >= self._thresh:
                self._states[engine_id] = CircuitState.OPEN
                self._open_until[engine_id] = time.monotonic() + self._recovery_timeout
                self._logger.warning("CB engine=%s CLOSED → OPEN after %d failures", engine_id, cnt)
            elif cur_state == CircuitState.HALF_OPEN:
                self._states[engine_id] = CircuitState.OPEN
                self._open_until[engine_id] = time.monotonic() + self._recovery_timeout
                self._logger.warning("CB engine=%s HALF_OPEN → OPEN (probe failed)", engine_id)

    def state_of(self, engine_id: str) -> CircuitState:
        return self._states.get(engine_id, CircuitState.CLOSED)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "enabled": self._bc,
            "engines": {
                eid: {
                    "state": self._states[eid].value,
                    "failures": self._failures[eid],
                    "half_open_count": self._half_open_count.get(eid, 0),
                }
                for eid in list(self._states.keys())
            },
        }


_global_federation_circuit: PerEngineCircuitBreaker | None = None


def get_federation_circuit() -> PerEngineCircuitBreaker:
    global _global_federation_circuit
    if _global_federation_circuit is None:
        _global_federation_circuit = PerEngineCircuitBreaker()
    return _global_federation_circuit
    def record_success(self) -> None:
        """BUG-007: fallback 成功也更新 last_success_time, 让熔断器状态正确流转."""
        self._last_success_time = time.monotonic()
        if self._state == CircuitState.HALF_OPEN:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
        self._failure_count = max(0, self._failure_count - 1)

    def record_failure(self) -> None:
        self._last_failure_time = time.monotonic()
        self._failure_count += 1
