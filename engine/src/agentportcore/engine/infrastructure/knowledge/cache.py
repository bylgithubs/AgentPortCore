from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from typing import Any


class _MemoryLock:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> _MemoryLock:
        await self._lock.acquire()
        return self

    async def __aexit__(self, *args: Any) -> None:
        self._lock.release()


class _MemoryCache:
    def __init__(self, max_size: int = 1024) -> None:
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max_size = max_size

    async def get(self, key: str) -> Any | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at and expires_at < time.time():
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        expires_at = (time.time() + ttl) if ttl else 0.0
        if key in self._data:
            self._data.move_to_end(key)
        self._data[key] = (expires_at, value)
        while len(self._data) > self._max_size:
            self._data.popitem(last=False)

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def delete_by_prefix(self, prefix: str) -> None:
        for k in list(self._data.keys()):
            if k.startswith(prefix):
                self._data.pop(k, None)

    def lock(self, key: str, ttl: int = 10):
        return _MemoryLock()


class _RedisCache:
    def __init__(self, url: str) -> None:
        self._url = url
        self._client = None

    def _get_client(self):
        if self._client is not None:
            return self._client
        try:
            import redis.asyncio as redis_async
        except ImportError:
            raise RuntimeError("redis package required: pip install 'agentportcore[cache]'")
        self._client = redis_async.from_url(self._url, decode_responses=True)
        return self._client

    async def get(self, key: str) -> Any | None:
        client = self._get_client()
        raw = await client.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return raw

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        client = self._get_client()
        payload = json.dumps(value, default=str)
        if ttl:
            await client.setex(key, ttl, payload)
        else:
            await client.set(key, payload)

    async def delete(self, key: str) -> None:
        client = self._get_client()
        await client.delete(key)

    async def delete_by_prefix(self, prefix: str) -> None:
        client = self._get_client()
        cursor = 0
        while True:
            cursor, keys = await client.scan(cursor, match=f"{prefix}*", count=100)
            if keys:
                await client.delete(*keys)
            if cursor == 0:
                break

    def lock(self, key: str, ttl: int = 10):
        client = self._get_client()
        return client.lock(key, timeout=ttl)


_cache: _MemoryCache | _RedisCache | None = None
_cache_enabled = False


def init_cache() -> None:
    global _cache, _cache_enabled
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    _cache_enabled = s.knowledge_cache_enabled
    if not _cache_enabled:
        _cache = _MemoryCache()
        return
    if s.redis_url:
        try:
            _cache = _RedisCache(s.redis_url)
        except Exception:
            _cache = _MemoryCache()
            _cache_enabled = False
    else:
        _cache = _MemoryCache()
        _cache_enabled = False


def get_cache():
    global _cache
    if _cache is None:
        init_cache()
    return _cache


def cache_enabled() -> bool:
    return _cache_enabled


def make_cache_key(*parts: Any, kb_id: str | None = None) -> str:
    raw = "::".join(str(p) for p in parts)
    h = hashlib.sha256(raw.encode()).hexdigest()[:16]
    if kb_id:
        return f"orchk:kb:{kb_id}:search:{h}"
    return f"orchk:{h}"


async def invalidate_kb_cache(kb_id: str) -> None:
    c = get_cache()
    await c.delete_by_prefix(f"orchk:kb:{kb_id}:")
