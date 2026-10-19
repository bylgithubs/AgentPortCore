from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class SandboxPort(Protocol):
    async def execute_python(
        self,
        code: str,
        *,
        timeout: int = 60,
    ) -> str: ...

    async def execute_command(
        self,
        command: str,
        *,
        timeout: int = 180,
        uid: str = "default-user",
        thread_id: str = "default",
    ) -> tuple[int, str, str]: ...
