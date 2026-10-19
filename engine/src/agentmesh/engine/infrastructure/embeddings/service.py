from __future__ import annotations

from loguru import logger

from agentmesh.engine.infrastructure.embeddings.adapter import get_embeddings_backend
from agentmesh.engine.infrastructure.embeddings.cache import get_embeddings_cache


async def get_embeddings(
    texts: list[str],
    model: str = "text-embedding-3-small",
    use_cache: bool = True,
) -> list[list[float]]:
    backend = get_embeddings_backend()
    cache = get_embeddings_cache()

    if use_cache:
        cache_key = cache.make_key(model, texts)
        cached = await cache.get(cache_key)
        if cached is not None and isinstance(cached, list) and cached and isinstance(cached[0], list):
            return cached

    result = await backend.embed(texts, model=model)

    if use_cache and result:
        try:
            cache_key = cache.make_key(model, texts)
            await cache.put(cache_key, result)
        except Exception:
            pass

    return result


def invalidate_client_cache() -> None:
    from agentmesh.engine.infrastructure.embeddings.adapter import invalidate_embeddings_backends
    invalidate_embeddings_backends()