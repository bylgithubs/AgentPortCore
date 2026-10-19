from __future__ import annotations

import os
from pathlib import Path

from loguru import logger


class LocalObjectStore:
    def __init__(self, base_dir: str = "./.agentmesh/object-store") -> None:
        self._base = Path(base_dir).expanduser().resolve()
        self._base.mkdir(parents=True, exist_ok=True)
        logger.info(f"LocalObjectStore root: {self._base}")

    def _full_path(self, key: str) -> Path:
        safe_key = key.lstrip("/").replace("..", "_")
        return self._base / safe_key

    async def put(self, key: str, data: bytes) -> str:
        p = self._full_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    async def get(self, key: str) -> bytes | None:
        p = self._full_path(key)
        if not p.exists():
            return None
        return p.read_bytes()

    async def delete(self, key: str) -> None:
        p = self._full_path(key)
        if p.exists():
            p.unlink()

    async def exists(self, key: str) -> bool:
        return self._full_path(key).exists()

    async def size(self, key: str) -> int:
        p = self._full_path(key)
        return p.stat().st_size if p.exists() else 0