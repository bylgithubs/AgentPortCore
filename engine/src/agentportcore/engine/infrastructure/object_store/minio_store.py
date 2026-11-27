from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from anyio.to_thread import run_sync
from loguru import logger


class MinioObjectStore:
    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str = "agentportcore-knowledge",
        use_ssl: bool = False,
    ) -> None:
        self._endpoint = endpoint
        self._access_key = access_key
        self._secret_key = secret_key
        self._bucket = bucket
        self._use_ssl = use_ssl
        self._client = None
        self._bucket_ensured = False
        logger.info(f"MinioObjectStore endpoint={endpoint} bucket={bucket}")

    def _get_client(self):
        if self._client is not None:
            return self._client
        try:
            from minio import Minio
        except ImportError:
            raise RuntimeError("minio package is required: pip install minio")
        self._client = Minio(
            self._endpoint,
            access_key=self._access_key,
            secret_key=self._secret_key,
            secure=self._use_ssl,
        )
        return self._client

    def _ensure_bucket_sync(self) -> None:
        client = self._get_client()
        try:
            if not client.bucket_exists(self._bucket):
                client.make_bucket(self._bucket)
                logger.info(f"MinioObjectStore: created bucket '{self._bucket}'")
        except Exception as exc:
            logger.warning(f"MinioObjectStore: bucket ensure failed for '{self._bucket}': {exc}")

    async def _ensure_bucket(self) -> None:
        if self._bucket_ensured:
            return
        try:
            await run_sync(self._ensure_bucket_sync)
        finally:
            self._bucket_ensured = True

    @staticmethod
    async def _call_sync(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        def _runner() -> Any:
            return func(*args, **kwargs)

        return await run_sync(_runner)

    def _tenant_key(self, key: str) -> str:
        """7.6.3 对象存储租户前缀隔离: key 前加 tenant/{tid}/ ; 无上下文 / 开关关闭时原样返回 (兼容后台任务)."""
        try:
            from agentportcore.engine.config.settings import get_settings

            if not get_settings().object_store_tenant_prefix_enabled:
                return key
            from agentportcore.engine.server.middleware import current_tenant

            tenant = current_tenant.get()
        except Exception:
            return key
        tid = getattr(tenant, "tenant_id", None)
        if not tid:
            return key
        prefix = f"tenant/{tid}/"
        return key if key.startswith(prefix) else f"{prefix}{key}"

    def _get_sse(self):
        """7.6.3 服务端加密上下文: 配置 kms_key_id 时返回 SseKMS, 否则 None (依赖服务端 bucket 默认加密). 任何异常降级不传 SSE, 不阻塞主流程."""
        try:
            from agentportcore.engine.config.settings import get_settings

            s = get_settings()
            if not s.object_store_sse_enabled or not s.object_store_sse_kms_key_id:
                return None
            from minio.sse import SseKMS

            return SseKMS(s.object_store_sse_kms_key_id, None)
        except Exception as exc:
            logger.debug(f"[minio_store] SSE context unavailable, fallback plain: {exc}")
            return None

    async def put(self, key: str, data: bytes) -> str:
        key = self._tenant_key(key)
        from io import BytesIO

        client = self._get_client()
        await self._ensure_bucket()
        data_stream = BytesIO(data)
        sse = self._get_sse()

        def _put() -> None:
            client.put_object(self._bucket, key, data_stream, length=len(data), sse=sse)

        await run_sync(_put)
        return f"minio://{self._bucket}/{key}"

    async def stream_put(self, key: str, stream, size: int | None = None) -> str:
        key = self._tenant_key(key)
        client = self._get_client()
        await self._ensure_bucket()

        sse = self._get_sse()

        def _put() -> None:
            length = size if size is not None else -1
            client.put_object(self._bucket, key, stream, length=length if length > 0 else -1, part_size=8 * 1024 * 1024, sse=sse)

        await run_sync(_put)
        return f"minio://{self._bucket}/{key}"

    async def get(self, key: str) -> bytes | None:
        key = self._tenant_key(key)
        client = self._get_client()

        def _get() -> bytes | None:
            try:
                response = client.get_object(self._bucket, key)
                return response.read()
            except Exception:
                return None

        return await run_sync(_get)

    async def download_to_file(self, key: str, dest_path: str) -> bool:
        key = self._tenant_key(key)
        client = self._get_client()
        await self._ensure_bucket()

        def _fget() -> bool:
            try:
                client.fget_object(self._bucket, key, dest_path)
                return True
            except Exception:
                return False

        return await run_sync(_fget)

    async def delete(self, key: str) -> None:
        key = self._tenant_key(key)
        client = self._get_client()

        def _del() -> None:
            with contextlib.suppress(Exception):
                client.remove_object(self._bucket, key)

        await run_sync(_del)

    async def exists(self, key: str) -> bool:
        key = self._tenant_key(key)
        client = self._get_client()

        def _exists() -> bool:
            try:
                client.stat_object(self._bucket, key)
                return True
            except Exception:
                return False

        return await run_sync(_exists)

    async def size(self, key: str) -> int:
        key = self._tenant_key(key)
        client = self._get_client()

        def _size() -> int:
            try:
                stat = client.stat_object(self._bucket, key)
                return stat.size
            except Exception:
                return 0

        return await run_sync(_size)

    async def list(self, prefix: str = "") -> list[dict[str, Any]]:
        prefix = self._tenant_key(prefix)
        client = self._get_client()
        await self._ensure_bucket()

        def _list() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            try:
                for obj in client.list_objects(self._bucket, prefix=prefix, recursive=True):
                    out.append({
                        "key": obj.object_name,
                        "size": obj.size,
                        "last_modified": str(obj.last_modified) if obj.last_modified else None,
                        "etag": getattr(obj, "etag", None),
                        "content_type": getattr(obj, "content_type", None),
                    })
            except Exception as exc:
                logger.warning(f"MinioObjectStore.list failed: {exc}")
            return out

        return await run_sync(_list)
