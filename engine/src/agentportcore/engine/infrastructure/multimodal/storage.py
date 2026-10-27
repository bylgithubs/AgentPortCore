from __future__ import annotations

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.object_store.base import ObjectStorePort
from loguru import logger

_multimodal_store: ObjectStorePort | None = None


def get_multimodal_store() -> ObjectStorePort:
    global _multimodal_store
    if _multimodal_store is not None:
        return _multimodal_store

    s = get_settings()
    if s.object_store_backend == "minio":
        from agentportcore.engine.infrastructure.object_store.minio_store import MinioObjectStore

        _multimodal_store = MinioObjectStore(
            endpoint=s.multimodal_minio_url.replace("http://", "").replace("https://", ""),
            access_key=s.multimodal_minio_access_key or s.object_store_access_key or "",
            secret_key=(
                s.multimodal_minio_secret_key.get_secret_value()
                if s.multimodal_minio_secret_key
                else (s.object_store_secret_key.get_secret_value() if s.object_store_secret_key else "")
            ),
            bucket=s.multimodal_minio_bucket,
            use_ssl=s.multimodal_minio_url.startswith("https://"),
        )
        logger.info(f"get_multimodal_store: using MinIO bucket '{s.multimodal_minio_bucket}'")
    else:
        import os as _os

        from agentportcore.engine.infrastructure.object_store.local_store import LocalObjectStore

        base = _os.path.join(s.object_store_local_dir, "multimodal")
        _multimodal_store = LocalObjectStore(base_dir=base)
        logger.info(f"get_multimodal_store: using local store at {base}")
    return _multimodal_store


def build_public_url(key: str) -> str:
    s = get_settings()
    if s.multimodal_minio_public_base:
        base = s.multimodal_minio_public_base.rstrip("/")
        return f"{base}/{key}"
    if s.multimodal_minio_url:
        url = s.multimodal_minio_url.rstrip("/")
        return f"{url}/{s.multimodal_minio_bucket}/{key}"
    return key
