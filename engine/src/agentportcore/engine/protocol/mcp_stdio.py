"""MCP stdio transport server — AgentPortCore 作为 subprocess 被外部 MCP client 启动

外部 MCP client（Claude Desktop, VS Code, 任何 MCP 兼容客户端）通过 stdin/stdout
和 AgentPortCore 通信。协议严格对齐 MCP 2026-07-28。

实现策略：
    AgentPortCore 的 MCPServerManager 提供 protocol + governance 层（permissions,
    rate_limit, input/output schema validation, resources, prompts, tasks）。
    两种 transport 模式共用同一治理层，仅 JSON-RPC 路由不同。

启动方式：
    python -m agentportcore.protocol.mcp_stdio
    agentportcore mcp-stdio --mode agentportcore
    agentportcore mcp-stdio --mode sdk --log-level debug

两种模式（--mode 参数 或 MCP_STDIO_MODE env var）：
    agentportcore (默认): handle_mcp_jsonrpc 原生路径，完整治理层
    sdk:              mcp SDK Server decorator 模式，SDK session 管理 + 主动通知
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys

from agentportcore.engine import __version__
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from agentportcore.engine.protocol.mcp_server import handle_mcp_jsonrpc, mcp_server_manager
from loguru import logger


async def _init_tools() -> None:
    try:
        mcp_server_manager.build_agent_tools()
    except Exception as exc:
        logger.warning(f"Failed to auto-register agent tools for stdio mode: {exc}")


def _install_signal_handlers() -> asyncio.Event:
    """安装 SIGINT/SIGTERM handler，返回 shutdown event"""
    loop = asyncio.get_running_loop()
    shutdown_event = asyncio.Event()

    def _handler(signum, frame):
        logger.info(f"Received signal {signum}, initiating graceful shutdown")
        loop.call_soon_threadsafe(shutdown_event.set)

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)
    return shutdown_event


def _set_log_level(level: str) -> None:
    logger.remove()
    logger.add(sys.stderr, level=level.upper())


# ═══════════════════════════════════════════════════════════
# 模式 1: AgentPortCore 原生 stdio（默认）
# ═══════════════════════════════════════════════════════════


async def run_stdio_agentportcore() -> None:
    """handle_mcp_jsonrpc 原生路径，走完整治理层"""
    await _init_tools()

    loop = asyncio.get_running_loop()
    shutdown = _install_signal_handlers()

    logger.info(
        f"MCP stdio server (agentportcore mode) ready: "
        f"{len(mcp_server_manager._tools)} tools, "
        f"{len(mcp_server_manager._resources)} resources, "
        f"{len(mcp_server_manager._prompts)} prompts, "
        f"{len(mcp_server_manager._tasks)} tasks"
    )

    async def _read_loop() -> None:
        while not shutdown.is_set():
            try:
                raw = await loop.run_in_executor(None, sys.stdin.buffer.readline)
            except (EOFError, OSError):
                logger.info("MCP stdin closed")
                break

            if not raw:
                break

            try:
                text = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace").strip()

            if not text:
                continue

            try:
                request = json.loads(text)
            except json.JSONDecodeError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out_bytes = (json.dumps(err_resp) + "\n").encode("utf-8")
                await loop.run_in_executor(None, sys.stdout.buffer.write, out_bytes)
                await loop.run_in_executor(None, sys.stdout.buffer.flush)
                continue

            try:
                result = await handle_mcp_jsonrpc(request)
            except Exception as exc:
                logger.error(f"MCP stdio handler error: {exc}", exc_info=True)
                req_id = request.get("id")
                result = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": f"Internal error: {exc}"},
                }

            if result is not None:
                out_bytes = (json.dumps(result) + "\n").encode("utf-8")
                await loop.run_in_executor(None, sys.stdout.buffer.write, out_bytes)
                await loop.run_in_executor(None, sys.stdout.buffer.flush)

    try:
        read_task = safe_create_task(_read_loop(), name='mcp_read_loop')
        shutdown_task = safe_create_task(shutdown.wait(), name='mcp_shutdown_wait')
        done, pending = await asyncio.wait([read_task, shutdown_task], return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            if t.exception():
                logger.warning(f"stdio task exception: {t.exception()}")
    finally:
        logger.info("MCP stdio server (agentportcore mode) shut down cleanly")


# ═══════════════════════════════════════════════════════════
# 模式 2: mcp SDK Server decorator 模式
# ═══════════════════════════════════════════════════════════


async def run_stdio_sdk() -> None:
    """mcp SDK Server + stdio。通过构造函数 handler 注册 tools, resources, prompts, logging

    SDK 额外能力（agentportcore 模式没有）：
    - session.send_progress_notification() 主动推进度给 client
    - session.send_tool_list_changed() 工具列表变更通知
    - session.send_log_message() 结构化日志推给 client
    - session.send_ping() SDK 级 keep-alive
    - 多 session 并发（不同 client 各自独立状态）
    """
    from mcp.server import InitializationOptions, Server, ServerRequestContext
    from mcp.server.stdio import stdio_server
    from mcp.types import (
        CallToolResult,
        EmptyResult,
        GetPromptResult,
        ListPromptsResult,
        ListResourcesResult,
        ListToolsResult,
        Prompt,
        PromptMessage,
        ReadResourceResult,
        Resource,
        TextContent,
    )
    from mcp.types import (
        Tool as MCPToolSchema,
    )

    await _init_tools()

    async def _on_list_tools(ctx: ServerRequestContext, params=None) -> ListToolsResult:
        tools = []
        for t in mcp_server_manager.list_tools():
            tools.append(
                MCPToolSchema(
                    name=t["name"],
                    description=t.get("description", ""),
                    inputSchema=t.get("inputSchema", {"type": "object", "properties": {}}),
                )
            )
        return ListToolsResult(tools=tools)

    async def _on_call_tool(ctx: ServerRequestContext, params) -> CallToolResult:
        arguments = getattr(params, "arguments", {}) or {}
        result = await mcp_server_manager.call_tool(params.name, arguments)
        content_list = []
        for c in result.get("content", []):
            if c.get("type") == "text":
                content_list.append(TextContent(type="text", text=c["text"]))
        return CallToolResult(
            content=content_list or [TextContent(type="text", text="")],
            isError=result.get("isError", False),
        )

    async def _on_list_resources(ctx: ServerRequestContext, params=None) -> ListResourcesResult:
        resources = [
            Resource(
                uri="agentportcore://info",
                name="AgentPortCore Info",
                description="AgentPortCore server metadata",
                mimeType="application/json",
            )
        ]
        for r in mcp_server_manager.list_resources():
            resources.append(
                Resource(
                    uri=r["uri"],
                    name=r.get("name", r["uri"]),
                    description=r.get("description"),
                    mimeType=r.get("mimeType", "application/json"),
                )
            )
        return ListResourcesResult(resources=resources)

    async def _on_read_resource(ctx: ServerRequestContext, params) -> ReadResourceResult:
        import json as _json

        uri = str(params.uri)
        if uri == "agentportcore://info":
            info = {
                "server": "AgentPortCore",
                "version": __version__,
                "tools_count": len(mcp_server_manager._tools),
                "resources_count": len(mcp_server_manager._resources),
                "prompts_count": len(mcp_server_manager._prompts),
                "tasks_count": len(mcp_server_manager._tasks),
            }
            return ReadResourceResult(
                contents=[TextContent(type="text", text=_json.dumps(info, indent=2, ensure_ascii=False))]
            )

        result = await mcp_server_manager.read_resource(uri)
        if result and result.get("content"):
            return ReadResourceResult(contents=[TextContent(type="text", text=str(result["content"]))])
        raise ValueError(f"Resource not found: {uri}")

    async def _on_list_prompts(ctx: ServerRequestContext, params=None) -> ListPromptsResult:
        prompts = []
        for p in mcp_server_manager.list_prompts():
            prompts.append(
                Prompt(
                    name=p["name"],
                    description=p.get("description", ""),
                    arguments=[],
                )
            )
        return ListPromptsResult(prompts=prompts)

    async def _on_get_prompt(ctx: ServerRequestContext, params) -> GetPromptResult:
        arguments = getattr(params, "arguments", {}) or {}
        result = await mcp_server_manager.get_prompt(params.name, arguments)

        messages = []
        for msg in result.get("messages", []):
            content = msg.get("content", {})
            messages.append(
                PromptMessage(
                    role=msg.get("role", "user"),
                    content=TextContent(type="text", text=content.get("text", "")),
                )
            )
        return GetPromptResult(messages=messages, description=result.get("description"))

    async def _on_set_logging_level(ctx: ServerRequestContext, params) -> EmptyResult:
        _set_log_level(str(params.level))
        return EmptyResult()

    async def _on_progress(ctx: ServerRequestContext, params) -> None:
        mcp_server_manager.handle_progress_notification(
            {
                "progressToken": getattr(params, "progressToken", None),
                "progress": getattr(params, "progress", 0),
                "total": getattr(params, "total", None),
                "message": getattr(params, "message", ""),
            }
        )

    server = Server(
        "AgentPortCore",
        version=__version__,
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
        on_list_resources=_on_list_resources,
        on_read_resource=_on_read_resource,
        on_list_prompts=_on_list_prompts,
        on_get_prompt=_on_get_prompt,
        on_set_logging_level=_on_set_logging_level,
        on_progress=_on_progress,
    )

    from mcp.types import ServerCapabilities

    init_opts = InitializationOptions(
        server_name="AgentPortCore",
        server_version=__version__,
        capabilities=ServerCapabilities(),
    )

    shutdown = _install_signal_handlers()
    logger.info(
        f"MCP stdio server (sdk mode) ready: "
        f"{len(mcp_server_manager._tools)} tools, "
        f"{len(mcp_server_manager._resources)} resources, "
        f"{len(mcp_server_manager._prompts)} prompts"
    )

    async with stdio_server() as (read_stream, write_stream):
        run_task = safe_create_task(server.run(read_stream, write_stream, init_opts, raise_exceptions=False), name='mcp_server_run')
        shutdown_task = safe_create_task(shutdown.wait(), name='mcp_shutdown_wait')
        try:
            _done, pending = await asyncio.wait([run_task, shutdown_task], return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            if shutdown.is_set() and not run_task.done():
                run_task.cancel()
        finally:
            logger.info("MCP stdio server (sdk mode) shut down cleanly")


# ═══════════════════════════════════════════════════════════
# 统一入口
# ═══════════════════════════════════════════════════════════


async def run_stdio(mode: str | None = None, log_level: str = "INFO") -> None:
    _set_log_level(log_level)
    resolved_mode = mode or os.environ.get("MCP_STDIO_MODE", "agentportcore").lower()
    if resolved_mode == "sdk":
        await run_stdio_sdk()
    else:
        await run_stdio_agentportcore()


def main(mode: str | None = None, log_level: str = "INFO") -> None:
    asyncio.run(run_stdio(mode=mode, log_level=log_level))


if __name__ == "__main__":
    main()
