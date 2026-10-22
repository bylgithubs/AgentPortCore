from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class MCPServerConfig:
    name: str = "agentportcore-mcp-ecosystem"
    transport: str = "stdio"
    http_host: str = "0.0.0.0"
    http_port: int = 8765
    tools: list[str] = field(default_factory=list)


class MCPServerRunner:
    def __init__(self, config: MCPServerConfig | None = None):
        self._config = config or MCPServerConfig()
        self._tools: dict[str, Any] = {}
        self._running = False

    def register_tool(self, name: str, handler: Any) -> None:
        self._tools[name] = handler
        logger.info(f"MCP Server registered tool: {name}")

    async def start(self) -> None:
        if self._running:
            logger.warning("MCP Server already running")
            return
        self._running = True
        logger.info(f"MCP Server starting transport={self._config.transport} tools={len(self._tools)}")

    async def stop(self) -> None:
        self._running = False
        logger.info("MCP Server stopped")

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        handler = self._tools.get(name)
        if handler is None:
            raise ValueError(f"Unknown tool: {name}")
        args = arguments or {}
        if asyncio.iscoroutinefunction(handler):
            return await handler(**args)
        return handler(**args)

    def list_tools(self) -> list[str]:
        return list(self._tools.keys())
