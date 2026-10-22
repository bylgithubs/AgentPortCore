from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.server.schemas import RegisteredTool


class ToolRegistry:
    """工具注册中心（支持本地工具 + 远程 MCP 工具 + 内置工具）。"""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}
        self._callables: dict[str, Any] = {}

    def register(self, tool: RegisteredTool, callable_fn: Any | None = None) -> None:
        self._tools[tool.tool_id] = tool
        if callable_fn is not None:
            self._callables[tool.tool_id] = callable_fn
        logger.info(f"ToolRegistry: registered tool={tool.tool_id}, source={tool.source}")

    def unregister(self, tool_id: str) -> bool:
        if tool_id in self._tools:
            del self._tools[tool_id]
            self._callables.pop(tool_id, None)
            return True
        return False

    def get(self, tool_id: str) -> RegisteredTool | None:
        return self._tools.get(tool_id)

    def get_callable(self, tool_id: str) -> Any | None:
        return self._callables.get(tool_id)

    def list_all(self) -> list[RegisteredTool]:
        return list(self._tools.values())

    def list_by_source(self, source: Literal["local", "mcp_remote", "builtin"]) -> list[RegisteredTool]:
        return [t for t in self._tools.values() if t.source == source]


tool_registry = ToolRegistry()
