from __future__ import annotations

import asyncio
import secrets
import shutil
from pathlib import Path


class WorkspaceSecurityError(Exception):
    pass


class LocalWorkspace:
    def __init__(self, base_dir: Path | str, session_id: str | None = None) -> None:
        self._base_dir = Path(base_dir)
        self._session_id = session_id or secrets.token_hex(8)
        self._workspace_dir = self._base_dir / self._session_id
        self._workspace_dir.mkdir(parents=True, exist_ok=True)

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def workspace_dir(self) -> Path:
        return self._workspace_dir

    def resolve_path(self, relative_path: str) -> Path:
        if relative_path.startswith("/"):
            raise WorkspaceSecurityError(f"Absolute paths are blocked: {relative_path}")
        resolved = (self._workspace_dir / relative_path).resolve()
        workspace_resolved = self._workspace_dir.resolve()
        if not str(resolved).startswith(str(workspace_resolved) + "/") and resolved != workspace_resolved:
            raise WorkspaceSecurityError(f"Path traversal detected: {relative_path}")
        return resolved

    def ensure_dir(self, relative_path: str) -> Path:
        target = self.resolve_path(relative_path)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def write_file(self, relative_path: str, content: str | bytes) -> Path:
        target = self.resolve_path(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)
        return target

    def read_file(self, relative_path: str, as_bytes: bool = False) -> str | bytes:
        target = self.resolve_path(relative_path)
        if not target.exists():
            raise FileNotFoundError(relative_path)
        if as_bytes:
            return target.read_bytes()
        return target.read_text()

    def delete_path(self, relative_path: str) -> None:
        target = self.resolve_path(relative_path)
        if not target.exists():
            return
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

    def file_exists(self, relative_path: str) -> bool:
        try:
            target = self.resolve_path(relative_path)
        except WorkspaceSecurityError:
            return False
        return target.exists()

    def list_files(self, recursive: bool = False) -> list[dict]:
        entries = []
        it = self._workspace_dir.rglob("*") if recursive else self._workspace_dir.iterdir()
        for p in it:
            rel = str(p.relative_to(self._workspace_dir))
            entries.append({
                "name": p.name,
                "path": rel,
                "is_dir": p.is_dir(),
                "size": p.stat().st_size if p.is_file() else 0,
            })
        return entries

    def tree(self) -> dict:
        return self._build_tree(self._workspace_dir)

    def _build_tree(self, path: Path) -> dict:
        info = {
            "name": path.name,
            "path": str(path.relative_to(self._workspace_dir)),
            "is_dir": path.is_dir(),
            "size": path.stat().st_size if path.is_file() else 0,
            "children": [],
        }
        if path.is_dir():
            for child in sorted(path.iterdir()):
                info["children"].append(self._build_tree(child))
        return info

    def disk_usage(self) -> int:
        total = 0
        for p in self._workspace_dir.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return total

    def cleanup(self) -> None:
        if self._workspace_dir.exists():
            shutil.rmtree(self._workspace_dir)

    def copy_into(self, source_path: str | Path, dest_relative: str) -> Path:
        src = Path(source_path)
        if not src.exists():
            raise FileNotFoundError(source_path)
        dest = self.resolve_path(dest_relative)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        return dest

    def temp_dir(self) -> Path:
        import tempfile
        td = Path(tempfile.mkdtemp(dir=str(self._workspace_dir)))
        return td


async def async_write_file(workspace: LocalWorkspace, relative_path: str, content: str | bytes) -> Path:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, workspace.write_file, relative_path, content)


async def async_read_file(workspace: LocalWorkspace, relative_path: str, as_bytes: bool = False) -> str | bytes:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, workspace.read_file, relative_path, as_bytes)


async def async_list_files(workspace: LocalWorkspace, recursive: bool = False) -> list[dict]:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, workspace.list_files, recursive)
