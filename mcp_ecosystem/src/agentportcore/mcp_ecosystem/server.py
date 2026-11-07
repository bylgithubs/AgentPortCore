from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from agentportcore.mcp_ecosystem.tools import get_multimodal_tools
from loguru import logger
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolResult,
    ListToolsResult,
    TextContent,
    Tool,
)


@dataclass
class MCPServerConfig:
    name: str = "agentportcore-mcp-ecosystem"
    version: str = "0.1.0"
    transport: str = "stdio"
    http_host: str = "0.0.0.0"
    http_port: int = 8765
    streamable_http_path: str = "/mcp"
    tools: list[str] = field(default_factory=list)


class MCPServerRunner:
    """基于官方 MCP SDK 的多模态 MCP 服务端。

    支持两种传输：
      - stdio: 本地嵌入式模式，通过 stdin/stdout 通信
      - streamable_http: HTTP 服务模式，支持负载均衡

    暴露多模态能力：OCR / 视觉分析 / 表格提取 / 图像生成 / 语音转写
    """

    def __init__(self, config: MCPServerConfig | None = None) -> None:
        self._config = config or MCPServerConfig()
        self._tool_handlers: dict[str, Any] = {}
        self._tool_defs: list[dict[str, Any]] = []
        self._running = False
        self._setup_tools()
        self._server = Server(
            name=self._config.name,
            version=self._config.version,
            on_list_tools=self._on_list_tools,
            on_call_tool=self._on_call_tool,
        )

    def _setup_tools(self) -> None:
        tools = get_multimodal_tools()
        for tool_def in tools:
            name = tool_def["name"]
            self._tool_handlers[name] = tool_def["handler"]
            self._tool_defs.append(tool_def)
            logger.info(f"MCP Server registered tool: {name}")

    async def _on_list_tools(self, ctx: Any, params: Any) -> ListToolsResult:
        return ListToolsResult(
            tools=[
                Tool(
                    name=t["name"],
                    description=t["description"],
                    input_schema=t["input_schema"],
                )
                for t in self._tool_defs
            ]
        )

    async def _on_call_tool(self, ctx: Any, params: Any) -> CallToolResult:
        name = params.name
        arguments = params.arguments or {}
        handler = self._tool_handlers.get(name)
        if handler is None:
            return CallToolResult(
                content=[TextContent(type="text", text=f"Unknown tool: {name}")],
                is_error=True,
            )
        try:
            if asyncio.iscoroutinefunction(handler):
                result = await handler(**arguments)
            else:
                result = handler(**arguments)
            text = result if isinstance(result, str) else str(result)
            return CallToolResult(content=[TextContent(type="text", text=text)])
        except Exception as exc:
            logger.exception(f"MCP tool {name} failed")
            return CallToolResult(
                content=[TextContent(type="text", text=f"Tool {name} error: {exc}")],
                is_error=True,
            )

    async def start(self) -> None:
        if self._running:
            logger.warning("MCP Server already running")
            return
        self._running = True
        transport = self._config.transport
        logger.info(f"MCP Server starting transport={transport} tools={len(self._tool_handlers)}")

        if transport == "stdio":
            await self._run_stdio()
        elif transport == "streamable_http":
            await self._run_streamable_http()
        else:
            raise ValueError(f"Unsupported transport: {transport}")

    async def _run_stdio(self) -> None:
        async with stdio_server() as (read_stream, write_stream):
            await self._server.run(
                read_stream,
                write_stream,
                self._server.create_initialization_options(),
            )

    async def _run_streamable_http(self) -> None:
        import uvicorn

        app = self._server.streamable_http_app(streamable_http_path=self._config.streamable_http_path)
        config = uvicorn.Config(app, host=self._config.http_host, port=self._config.http_port, log_level="info")
        server = uvicorn.Server(config)
        await server.serve()

    async def stop(self) -> None:
        self._running = False
        logger.info("MCP Server stopped")

    def list_tools(self) -> list[str]:
        return list(self._tool_handlers.keys())


def create_runner(config: MCPServerConfig | None = None) -> MCPServerRunner:
    return MCPServerRunner(config=config)


async def main() -> None:
    import os

    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    config = MCPServerConfig(transport=transport)
    runner = create_runner(config)
    try:
        await runner.start()
    except KeyboardInterrupt:
        await runner.stop()


if __name__ == "__main__":
    asyncio.run(main())
