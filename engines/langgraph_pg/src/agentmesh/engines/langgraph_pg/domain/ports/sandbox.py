from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class SandboxPort(Protocol):
    """沙箱会话抽象。"""

    async def create_session(self, **kwargs) -> str: ...

    async def exec(self, session_id: str, command: str, **kwargs) -> dict[str, Any]: ...

    async def destroy(self, session_id: str) -> None: ...
