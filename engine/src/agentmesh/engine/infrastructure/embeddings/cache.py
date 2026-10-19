from __future__ import annotations

import hashlib
from typing import Protocol, runtime_checkable


@runtime_checkable
class EmbeddingsCachePort(Protocol):
    def make_key(self, model: str, texts: list[str]) -> str: ...

    async def get(self, key: str) -> list[float] | None: ...

    async def put(self, key: str, value: list[float] | list[list[float]], *, ttl: int = 3600) -> None: ...


class InMemoryEmbeddingsCache:
    def __init__(self) -> None:
        self._store: dict[str, list[float]] = {}

    def make_key(self, model: str, texts: list[str]) -> str:
        h = hashlib.md5("|".join(texts).encode()).hexdigest()[:16]
        return f"{model}:{h}"

    async def get(self, key: str) -> list[float] | None:
        return self._store.get(key)

    async def put(
        self, key: str, value: list[float] | list[list[float]], *, ttl: int = 3600
    ) -> None:
        self._store[key] = value


class RedisEmbeddingsCache:
    def __init__(self, redis_client: Any | None = None, *, default_ttl: int = 3600) -> None:
        self._redis = redis_client
        self._default_ttl = default_ttl

    def make_key(self, model: str, texts: list[str]) -> str:
        h = hashlib.md5("|".join(texts).encode()).hexdigest()[:16]
        return f"emb:{model}:{h}"

    async def get(self, key: str) -> list[float] | None:
        if self._redis is None:
            return None
        try:
            raw = await self._redis.get(key)
            if raw is None:
                return None
            import json
            return json.loads(raw)
        except Exception:
            return None

    async def put(
        self, key: str, value: list[float] | list[list[float]], *, ttl: int = 3600
    ) -> None:
        if self._redis is None:
            return
        try:
            import json
            await self._redis.setex(key, ttl or self._default_ttl, json.dumps(value))
        except Exception:
            pass


_cache_instance: EmbeddingsCachePort | None = None


def get_embeddings_cache() -> EmbeddingsCachePort:
    global _cache_instance
    if _cache_instance is None:
        try:
            from agentmesh.engine.config.settings import get_settings
            from agentmesh.engine.infrastructure.knowledge.cache import get_redis_client
            s = get_settings()
            if s.redis_url:
                _cache_instance = RedisEmbeddingsCache(get_redis_client())
            else:
                _cache_instance = InMemoryEmbeddingsCache()
        except Exception:
            _cache_instance = InMemoryEmbeddingsCache()
    return _cache_instance