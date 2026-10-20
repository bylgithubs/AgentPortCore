from __future__ import annotations

from typing import TYPE_CHECKING

from agenthexcore.engine.config.settings import get_settings
from agenthexcore.engine.infrastructure.object_store.local_store import LocalObjectStore
from agenthexcore.engine.infrastructure.object_store.minio_store import MinioObjectStore

if TYPE_CHECKING:
    from agenthexcore.engine.infrastructure.object_store.base import ObjectStorePort

_store: ObjectStorePort | None = None


def get_object_store() -> ObjectStorePort:
    global _store
    if _store is not None:
        return _store
    s = get_settings()
    if s.object_store_backend == "minio":
        _store = MinioObjectStore(
            endpoint=s.object_store_endpoint,
            access_key=s.object_store_access_key or "",
            secret_key=s.object_store_secret_key or "",
            bucket=s.object_store_bucket,
            use_ssl=s.object_store_use_ssl,
        )
    else:
        _store = LocalObjectStore(base_dir=s.object_store_local_dir)
    return _store
