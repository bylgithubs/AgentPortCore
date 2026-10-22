from __future__ import annotations

from typing import TYPE_CHECKING

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.object_store.local_store import LocalObjectStore

if TYPE_CHECKING:
    from agentportcore.engine.infrastructure.object_store.base import ObjectStorePort

_store: ObjectStorePort | None = None
_fallback_triggered: bool = False


def get_object_store() -> ObjectStorePort:
    global _store
    if _store is not None:
        return _store
    s = get_settings()
    if s.object_store_backend == "minio":
        from agentportcore.engine.infrastructure.object_store.minio_store import MinioObjectStore

        _store = MinioObjectStore(
            endpoint=s.object_store_endpoint,
            access_key=s.object_store_access_key or "",
            secret_key=s.object_store_secret_key.get_secret_value() if s.object_store_secret_key else "",
            bucket=s.object_store_bucket,
            use_ssl=s.object_store_use_ssl,
        )
    else:
        _store = LocalObjectStore(base_dir=s.object_store_local_dir)
    return _store


def get_object_store_status() -> dict:
    global _fallback_triggered
    s = get_settings()
    actual_backend = "unknown"
    if _store is not None:
        actual_backend = type(_store).__name__
    return {
        "configured": s.object_store_backend,
        "actual": actual_backend,
        "degraded": _fallback_triggered,
    }


async def warmup_object_store(max_retries: int = 3) -> None:
    import asyncio as _aio
    import time as _time_mod

    from loguru import logger

    s = get_settings()
    backend = s.object_store_backend
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            store = get_object_store()
            ensure = getattr(store, "_ensure_bucket", None)
            if ensure is not None and callable(ensure):
                await ensure()
            logger.info(f"object_store [{backend}] warmup OK (attempt {attempt})")
            return
        except Exception as exc:
            last_exc = exc
            logger.warning(f"object_store [{backend}] warmup attempt {attempt}/{max_retries} failed: {exc}")
            if attempt < max_retries:
                await _aio.sleep(1.5 * attempt)

    if backend == "minio":
        logger.error(
            f"object_store minio warmup failed after {max_retries} retries "
            f"(last: {last_exc}); falling back to LocalObjectStore"
        )
        global _store, _fallback_triggered
        _store = LocalObjectStore(base_dir=s.object_store_local_dir)
        _fallback_triggered = True
        logger.warning(f"object_store switched to local fallback at {s.object_store_local_dir}")