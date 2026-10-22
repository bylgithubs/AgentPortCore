from __future__ import annotations

import contextlib
from typing import Any

from agentportcore.engine.config.settings import get_settings
from loguru import logger


class MCPClientManager:
    """2026 MCP 协议客户端管理器：发现并接入远程 MCP Server。

    支持 agent addressing（通过 URI 寻址到具体 Agent）。
    """

    def __init__(self) -> None:
        self._connections: dict[str, Any] = {}

    async def connect(self, endpoint: str) -> bool:
        try:
            settings = get_settings()
            if not settings.mcp_enabled:
                logger.warning("MCP disabled by configuration")
                return False

            from mcp import ClientSession

            session = ClientSession(endpoint)
            await session.initialize()
            self._connections[endpoint] = session
            logger.info(f"MCP: connected to {endpoint}")
            return True
        except Exception as exc:
            logger.warning(f"MCP connect failed for {endpoint}: {exc}")
            return False

    async def disconnect(self, endpoint: str) -> None:
        session = self._connections.pop(endpoint, None)
        if session:
            with contextlib.suppress(Exception):
                await session.close()

    async def list_tools(self, endpoint: str) -> list[dict[str, Any]]:
        session = self._connections.get(endpoint)
        if not session:
            return []
        try:
            result = await session.list_tools()
            return result.tools if hasattr(result, "tools") else []
        except Exception as exc:
            logger.warning(f"MCP list_tools failed for {endpoint}: {exc}")
            return []

    async def call_tool(self, endpoint: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        session = self._connections.get(endpoint)
        if not session:
            return None
        try:
            result = await session.call_tool(tool_name, arguments=arguments)
            return result
        except Exception as exc:
            logger.error(f"MCP call_tool failed: {endpoint}/{tool_name}: {exc}")
            return None


mcp_client_manager = MCPClientManager()
