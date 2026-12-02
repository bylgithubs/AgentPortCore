"""CircuitBreaker 分布式状态持久化 — PG 为主, Redis 为热缓存, 内存为兜底。

持久化链路: PG circuit_breaker_state_v20 (最终一致) ← Redis 热缓存 ← 内存
当 Redis 不可用时直接读 PG, PG 不可用时用内存。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any


class CircuitBreakerStateStore:
    """CircuitBreaker 状态存储 — PG 主存 + Redis 热缓存 + 内存兜底三层."""

    def __init__(
        self,
        redis_url: str | None = None,
        prefix: str = "cb",
        pg_pool: Any | None = None,
    ) -> None:
        self._prefix = prefix
        self._redis = None
        self._pg_pool = pg_pool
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

    @property
    def is_pg_available(self) -> bool:
        return self._pg_pool is not None

    def _key(self, level: str, field: str) -> str:
        return f"{self._prefix}:{field}:{level}"

    def _pg_get(self, level: str, field: str, default: Any = None) -> Any:
        if not self._pg_pool:
            return default
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                return default
            return asyncio.run(self._pg_get_async(level, field, default))
        except RuntimeError:
            return default
        except Exception:
            return default

    async def _pg_get_async(self, level: str, field: str, default: Any = None) -> Any:
        try:
            async with self._pg_pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT state_json FROM circuit_breaker_state_v20 WHERE level_key = $1",
                    level,
                )
                if row:
                    data = json.loads(row["state_json"])
                    return data.get(field, default)
                return default
        except Exception:
            return default

    async def _pg_set_async(self, level: str, data: dict[str, Any]) -> None:
        if not self._pg_pool:
            return
        try:
            async with self._pg_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO circuit_breaker_state_v20 (level_key, state_json, updated_at)
                    VALUES ($1, $2, NOW())
                    ON CONFLICT (level_key) DO UPDATE
                    SET state_json = EXCLUDED.state_json, updated_at = NOW()
                    """,
                    level,
                    json.dumps(data),
                )
        except Exception:
            pass

    def _pg_set(self, level: str, data: dict[str, Any]) -> None:
        if not self._pg_pool:
            return
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self._pg_set_async(level, data))
            else:
                asyncio.run(self._pg_set_async(level, data))
        except RuntimeError:
            pass
        except Exception:
            pass

    def get_failures(self, level: str) -> int:
        if self._redis:
            raw = self._redis.get(self._key(level, "failures"))
            if raw:
                return int(raw)
        pg_val = self._pg_get(level, "failures")
        if pg_val is not None:
            return int(pg_val)
        return self._fallback.get(level, {}).get("failures", 0)

    def inc_failures(self, level: str, threshold: int = 3) -> int:
        new_val = self.get_failures(level) + 1
        self._persist_field(level, "failures", new_val)
        return new_val

    def set_open_until(self, level: str, timestamp: float) -> None:
        self._persist_field(level, "open_until", timestamp)

    def get_open_until(self, level: str) -> float:
        if self._redis:
            raw = self._redis.get(self._key(level, "open_until"))
            if raw:
                return float(raw)
        pg_val = self._pg_get(level, "open_until")
        if pg_val is not None:
            return float(pg_val)
        return self._fallback.get(level, {}).get("open_until", 0.0)

    def set_probes_open(self, level: str, open_state: bool) -> None:
        self._persist_field(level, "probes_open", open_state)

    def get_probes_open(self, level: str) -> bool:
        if self._redis:
            raw = self._redis.get(self._key(level, "probes_open"))
            if raw:
                return raw == "1"
        pg_val = self._pg_get(level, "probes_open")
        if pg_val is not None:
            return bool(pg_val)
        return self._fallback.get(level, {}).get("probes_open", False)

    def get_state(self, level: str) -> str:
        if self._redis:
            raw = self._redis.get(self._key(level, "state"))
            if raw:
                return str(raw)
        pg_val = self._pg_get(level, "state")
        if pg_val is not None:
            return str(pg_val)
        return self._fallback.get(level, {}).get("state", "CLOSED")

    def set_state(self, level: str, state: str) -> None:
        self._persist_field(level, "state", state)
        self._publish_state_change(level, state)

    def _persist_field(self, level: str, field: str, value: Any) -> None:
        if isinstance(value, bool):
            redis_val = "1" if value else "0"
        else:
            redis_val = str(value)
        if self._redis:
            self._redis.set(self._key(level, field), redis_val)
        self._fallback.setdefault(level, {})[field] = value
        self._pg_set(level, {field: value})

    def _publish_state_change(self, level: str, state: str) -> None:
        if not self._redis:
            return
        try:
            channel = f"{self._prefix}:state_changed:{level}"
            payload = json.dumps({"level": level, "state": state, "ts": time.time()})
            self._redis.publish(channel, payload)
        except Exception:
            pass

    def subscribe_state_changes(self, level: str) -> Any:
        if not self._redis:
            return None
        try:
            pubsub = self._redis.pubsub()
            pubsub.subscribe(f"{self._prefix}:state_changed:{level}")
            return pubsub
        except Exception:
            return None

    def get_half_open_calls(self, level: str) -> int:
        if self._redis:
            raw = self._redis.get(self._key(level, "half_open_calls"))
            if raw:
                return int(raw)
        pg_val = self._pg_get(level, "half_open_calls")
        if pg_val is not None:
            return int(pg_val)
        return self._fallback.get(level, {}).get("half_open_calls", 0)

    def inc_half_open_calls(self, level: str) -> int:
        new_val = self.get_half_open_calls(level) + 1
        self._persist_field(level, "half_open_calls", new_val)
        return new_val

    def reset_half_open_calls(self, level: str) -> None:
        if self._redis:
            self._redis.delete(self._key(level, "half_open_calls"))
        self._fallback.setdefault(level, {})["half_open_calls"] = 0
        self._pg_set(level, {"half_open_calls": 0})

    def reset(self, level: str) -> None:
        if self._redis:
            self._redis.delete(
                self._key(level, "failures"),
                self._key(level, "open_until"),
                self._key(level, "probes_open"),
                self._key(level, "state"),
                self._key(level, "half_open_calls"),
            )
        self._fallback.pop(level, None)
        self._pg_set(level, {})

    def get_snapshot(self, level: str) -> dict[str, Any]:
        backend = "redis" if self._redis else ("pg" if self._pg_pool else "memory")
        return {
            "failures": self.get_failures(level),
            "open_until": self.get_open_until(level),
            "probes_open": self.get_probes_open(level),
            "state": self.get_state(level),
            "half_open_calls": self.get_half_open_calls(level),
            "backend": backend,
        }


def get_circuit_breaker_store(
    redis_url: str | None = None, pg_pool: Any | None = None
) -> CircuitBreakerStateStore:
    return CircuitBreakerStateStore(redis_url=redis_url, pg_pool=pg_pool)
