from __future__ import annotations

import contextlib

from loguru import logger


class MinioObjectStore:
    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str = "agenthexcore-knowledge",
        use_ssl: bool = False,
    ) -> None:
        self._endpoint = endpoint
        self._access_key = access_key
        self._secret_key = secret_key
        self._bucket = bucket
        self._use_ssl = use_ssl
        self._client = None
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

    async def put(self, key: str, data: bytes) -> str:
        from io import BytesIO

        client = self._get_client()
        data_stream = BytesIO(data)
        client.put_object(self._bucket, key, data_stream, length=len(data))
        return f"minio://{self._bucket}/{key}"

    async def get(self, key: str) -> bytes | None:
        client = self._get_client()
        try:
            response = client.get_object(self._bucket, key)
            return response.read()
        except Exception:
            return None

    async def delete(self, key: str) -> None:
        client = self._get_client()
        with contextlib.suppress(Exception):
            client.remove_object(self._bucket, key)

    async def exists(self, key: str) -> bool:
        client = self._get_client()
        try:
            client.stat_object(self._bucket, key)
            return True
        except Exception:
            return False

    async def size(self, key: str) -> int:
        client = self._get_client()
        try:
            stat = client.stat_object(self._bucket, key)
            return stat.size
        except Exception:
            return 0
