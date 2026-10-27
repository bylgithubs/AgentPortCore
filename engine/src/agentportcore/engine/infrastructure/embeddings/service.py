from __future__ import annotations

import logging

from agentportcore.engine.infrastructure.embeddings.adapter import get_embeddings_backend
from agentportcore.engine.infrastructure.embeddings.cache import get_embeddings_cache
from agentportcore.engine.infrastructure.observability.otel_tracer import traced

logger = logging.getLogger(__name__)


def _current_backend_name() -> str:
    try:
        from agentportcore.engine.config.settings import get_settings

        return getattr(get_settings(), "embeddings_backend", "default") or "default"
    except Exception:
        return "default"


def _build_fallback_chain() -> list:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    primary = s.embeddings_backend
    chain = [primary]
    for fb in s.embeddings_fallback_chain:
        if fb not in chain:
            chain.append(fb)

    instances = []
    for name in chain:
        try:
            instances.append(get_embeddings_backend(name))
        except Exception as exc:
            logger.warning(f"failed to instantiate embeddings backend {name}: {exc}")
    return instances


@traced("embedding.get", attr_keys=("texts", "model",))
async def get_embeddings(
    texts: list[str],
    model: str = "text-embedding-3-small",
    use_cache: bool = True,
) -> list[list[float]]:
    cache = get_embeddings_cache()
    backend_name = _current_backend_name()

    if use_cache:
        cache_key = cache.make_key(model, texts, backend=backend_name)
        cached = await cache.get(cache_key)
        if cached is not None and isinstance(cached, list) and cached and isinstance(cached[0], list):
            return cached

    last_exc: Exception | None = None
    chain = _build_fallback_chain()
    if not chain:
        chain = [get_embeddings_backend()]

    for backend in chain:
        try:
            result = await backend.embed(texts, model=model)
            if use_cache and result:
                try:
                    cache_key = cache.make_key(model, texts, backend=backend_name)
                    await cache.put(cache_key, result)
                except Exception:
                    pass
            return result
        except Exception as exc:
            last_exc = exc
            logger.warning(f"embeddings backend {getattr(backend, '__class__', backend).__name__} failed, falling back: {exc}")

    raise RuntimeError(f"all embeddings backends failed: {last_exc!r}") from last_exc


def invalidate_client_cache() -> None:
    from agentportcore.engine.infrastructure.embeddings.adapter import invalidate_embeddings_backends

    invalidate_embeddings_backends()
