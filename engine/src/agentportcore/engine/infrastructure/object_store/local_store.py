from __future__ import annotations

from pathlib import Path

from loguru import logger


class LocalObjectStore:
    def __init__(self, base_dir: str = "./.agentportcore/object-store") -> None:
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
        return f"file://{p}"

    async def stream_put(self, key: str, stream, size: int | None = None) -> str:
        p = self._full_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb") as f:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                f.write(chunk)
        return f"file://{p}"

    async def get(self, key: str) -> bytes | None:
        from agentportcore.engine.infrastructure.object_store.uri import strip_object_store_scheme

        real = strip_object_store_scheme(key)
        p = Path(real) if real.startswith("/") else self._full_path(real)
        if not p.exists():
            return None
        return p.read_bytes()

    async def delete(self, key: str) -> None:
        from agentportcore.engine.infrastructure.object_store.uri import strip_object_store_scheme

        real = strip_object_store_scheme(key)
        p = Path(real) if real.startswith("/") else self._full_path(real)
        if p.exists():
            p.unlink()

    async def exists(self, key: str) -> bool:
        from agentportcore.engine.infrastructure.object_store.uri import strip_object_store_scheme

        real = strip_object_store_scheme(key)
        p = Path(real) if real.startswith("/") else self._full_path(real)
        return p.exists()

    async def size(self, key: str) -> int:
        from agentportcore.engine.infrastructure.object_store.uri import strip_object_store_scheme

        real = strip_object_store_scheme(key)
        p = Path(real) if real.startswith("/") else self._full_path(real)
        return p.stat().st_size if p.exists() else 0

    async def download_to_file(self, key: str, dest_path: str) -> bool:
        import shutil

        from agentportcore.engine.infrastructure.object_store.uri import strip_object_store_scheme

        real = strip_object_store_scheme(key)
        src = Path(real) if real.startswith("/") else self._full_path(real)
        if not src.exists():
            return False
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return True
