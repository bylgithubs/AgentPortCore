from __future__ import annotations

import asyncio
import time

from agentportcore.engine.domain.ports.rate_limiter import RateLimiterPort


class MemoryRateLimiter(RateLimiterPort):
    def __init__(self) -> None:
        self._windows: dict[str, list[float]] = {}
        self._lock = asyncio.Lock()

    async def try_acquire(self, key: str, limit_per_minute: int) -> bool:
        async with self._lock:
            now = time.monotonic()
            window = self._windows.get(key)
            if window is None:
                self._windows[key] = [now]
                return True

            window[:] = [t for t in window if now - t < 60]
            if len(window) >= limit_per_minute:
                return False

            window.append(now)
            return True

    async def get_remaining(self, key: str, limit_per_minute: int) -> int:
        async with self._lock:
            now = time.monotonic()
            window = self._windows.get(key, [])
            active = [t for t in window if now - t < 60]
            return max(0, limit_per_minute - len(active))

    async def reset(self, key: str) -> None:
        async with self._lock:
            self._windows.pop(key, None)
