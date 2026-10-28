from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable


@runtime_checkable
class ToolRegistryPort(Protocol):
    def register(self, tool: Any, callable_fn: Any | None = None) -> None: ...

    def unregister(self, tool_id: str) -> bool: ...

    def get(self, tool_id: str) -> Any | None: ...

    def get_callable(self, tool_id: str) -> Any | None: ...

    def list_all(self) -> list[Any]: ...

    def list_by_source(
        self, source: Literal["local", "mcp_remote", "builtin"]
    ) -> list[Any]: ...
