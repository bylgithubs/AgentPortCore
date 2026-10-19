from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class RateLimiterPort(Protocol):
    async def try_acquire(self, key: str, limit_per_minute: int) -> bool: ...

    async def get_remaining(self, key: str, limit_per_minute: int) -> int: ...

    async def reset(self, key: str) -> None: ...
