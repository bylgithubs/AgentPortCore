from __future__ import annotations

import shlex

from agentportcore.engine.domain.ports.sandbox import SandboxPort


class SandboxAdapter(SandboxPort):
    def __init__(self) -> None:
        from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

        self._manager = sandbox_manager

    async def execute_python(
        self,
        code: str,
        *,
        timeout: int = 60,
    ) -> str:
        rc, stdout, stderr = await self.execute_command(
            f"python3 -c {shlex.quote(code)}",
            timeout=timeout,
        )
        return f"exit_code={rc}\nstdout:\n{stdout}\nstderr:\n{stderr}"

    async def execute_command(
        self,
        command: str,
        *,
        timeout: int = 180,
        uid: str = "default-user",
        thread_id: str = "default",
    ) -> tuple[int, str, str]:
        session = await self._manager.acquire(uid, thread_id)
        return await self._manager.execute_checked(
            session.session_id, command, timeout=timeout, caller_uid=uid
        )

    def _session_id(self, uid: str, thread_id: str) -> str:
        import hashlib

        raw = f"{uid}:{thread_id}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    async def list_files(
        self,
        uid: str = "default-user",
        thread_id: str = "default",
        path: str = ".",
        *,
        recursive: bool = False,
    ) -> str:
        sid = self._session_id(uid, thread_id)
        await self._manager.acquire(uid, thread_id)
        files = self._manager.list_session_files(sid, path, recursive=recursive)
        if not files:
            return "(empty directory)"
        lines: list[str] = []
        for f in files:
            marker = "[DIR]" if f.get("is_dir") else "[FILE]"
            size = f.get("size", 0)
            size_str = f" ({size} bytes)" if size else ""
            lines.append(f"{marker} {f.get('path', f.get('name', ''))}{size_str}")
        return "\n".join(lines)

    async def read_file(
        self,
        path: str,
        uid: str = "default-user",
        thread_id: str = "default",
    ) -> str:
        sid = self._session_id(uid, thread_id)
        await self._manager.acquire(uid, thread_id)
        content = self._manager.read_session_file(sid, path)
        if isinstance(content, bytes):
            content = content.decode(errors="replace")
        return content

    async def write_file(
        self,
        path: str,
        content: str,
        uid: str = "default-user",
        thread_id: str = "default",
    ) -> str:
        sid = self._session_id(uid, thread_id)
        await self._manager.acquire(uid, thread_id)
        result = self._manager.write_session_file(sid, path, content)
        return f"written {result['bytes']} bytes to {result['path']}"

    async def delete_file(
        self,
        path: str,
        uid: str = "default-user",
        thread_id: str = "default",
    ) -> str:
        sid = self._session_id(uid, thread_id)
        await self._manager.acquire(uid, thread_id)
        result = self._manager.delete_session_file(sid, path)
        return f"deleted {result['path']} (existed={result['existed_before_delete']})"


_adapter: SandboxPort | None = None


def get_sandbox_adapter() -> SandboxPort:
    global _adapter
    if _adapter is None:
        _adapter = SandboxAdapter()
    return _adapter
