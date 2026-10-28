from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MCPClientPort(Protocol):
    async def connect(self, endpoint: str) -> bool: ...

    async def disconnect(self, endpoint: str) -> None: ...

    async def list_tools(self, endpoint: str) -> list[Any]: ...

    async def call_tool(
        self, endpoint: str, tool_name: str, arguments: dict[str, Any]
    ) -> Any: ...
