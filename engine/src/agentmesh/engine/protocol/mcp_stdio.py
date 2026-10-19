"""MCP stdio transport server — AgentMesh 作为 subprocess 被外部 MCP client 启动

外部 MCP client（Claude Desktop, VS Code, 任何 MCP 兼容客户端）通过 stdin/stdout
和 AgentMesh 通信。协议严格对齐 MCP 2026-07-28。

实现策略：
    AgentMesh 的 MCPServerManager 提供 protocol + governance 层（permissions,
    rate_limit, input/output schema validation, resources, prompts, tasks）。
    两种 transport 模式共用同一治理层，仅 JSON-RPC 路由不同。

启动方式：
    python -m agentmesh.protocol.mcp_stdio
    agentmesh mcp-stdio --mode agentmesh
    agentmesh mcp-stdio --mode sdk --log-level debug

两种模式（--mode 参数 或 MCP_STDIO_MODE env var）：
    agentmesh (默认): handle_mcp_jsonrpc 原生路径，完整治理层
    sdk:              mcp SDK Server decorator 模式，SDK session 管理 + 主动通知
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys

from loguru import logger

from agentmesh.engine.server.main import AGENTMESH_VERSION as __version__
from agentmesh.engine.protocol.mcp_server import handle_mcp_jsonrpc, mcp_server_manager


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
# 模式 1: AgentMesh 原生 stdio（默认）
# ═══════════════════════════════════════════════════════════


async def run_stdio_agentmesh() -> None:
    """handle_mcp_jsonrpc 原生路径，走完整治理层"""
    await _init_tools()

    loop = asyncio.get_running_loop()
    shutdown = _install_signal_handlers()

    logger.info(
        f"MCP stdio server (agentmesh mode) ready: "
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
        read_task = asyncio.create_task(_read_loop())
        shutdown_task = asyncio.create_task(shutdown.wait())
        done, pending = await asyncio.wait([read_task, shutdown_task], return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            if t.exception():
                logger.warning(f"stdio task exception: {t.exception()}")
    finally:
        logger.info("MCP stdio server (agentmesh mode) shut down cleanly")


# ═══════════════════════════════════════════════════════════
# 模式 2: mcp SDK Server decorator 模式
# ═══════════════════════════════════════════════════════════


async def run_stdio_sdk() -> None:
    """mcp SDK Server + stdio。decorator 全注册：tools, resources, prompts, progress, logging

    SDK 额外能力（agentmesh 模式没有）：
    - session.send_progress_notification() 主动推进度给 client
    - session.send_tool_list_changed() 工具列表变更通知
    - session.send_log_message() 结构化日志推给 client
    - session.send_ping() SDK 级 keep-alive
    - 多 session 并发（不同 client 各自独立状态）
    """
    from mcp.server import InitializationOptions, Server
    from mcp.server.stdio import stdio_server
    from mcp.types import (
        CallToolResult,
        ListPromptsResult,
        ListResourcesResult,
        ListToolsResult,
        Prompt,
        PromptMessage,
        Resource,
        TextContent,
    )

    await _init_tools()

    server = Server("AgentMesh", __version__)

    # ── Tools ──────────────────────────────────────────────

    @server.list_tools()
    async def sdk_list_tools() -> ListToolsResult:
        from mcp.types import Tool as MCPToolSchema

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

    @server.call_tool()
    async def sdk_call_tool(name: str, arguments: dict) -> CallToolResult:
        result = await mcp_server_manager.call_tool(name, arguments)
        content_list = []
        for c in result.get("content", []):
            if c.get("type") == "text":
                content_list.append(TextContent(type="text", text=c["text"]))
        return CallToolResult(
            content=content_list or [TextContent(type="text", text="")],
            isError=result.get("isError", False),
        )

    # ── Resources ──────────────────────────────────────────

    @server.list_resources()
    async def sdk_list_resources() -> ListResourcesResult:
        resources = [
            Resource(
                uri="agentmesh://info",
                name="AgentMesh Info",
                description="AgentMesh server metadata",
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

    @server.read_resource()
    async def sdk_read_resource(uri) -> str:
        if str(uri) == "agentmesh://info":
            import json as _json

            info = {
                "server": "AgentMesh",
                "version": __version__,
                "tools_count": len(mcp_server_manager._tools),
                "resources_count": len(mcp_server_manager._resources),
                "prompts_count": len(mcp_server_manager._prompts),
                "tasks_count": len(mcp_server_manager._tasks),
            }
            return _json.dumps(info, indent=2, ensure_ascii=False)

        result = await mcp_server_manager.read_resource(str(uri))
        if result and result.get("content"):
            return str(result["content"])
        raise ValueError(f"Resource not found: {uri}")

    # ── Prompts ─────────────────────────────────────────────

    @server.list_prompts()
    async def sdk_list_prompts() -> ListPromptsResult:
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

    @server.get_prompt()
    async def sdk_get_prompt(name: str, arguments: dict | None = None):
        result = await mcp_server_manager.get_prompt(name, arguments or {})
        from mcp.types import GetPromptResult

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

    # ── Progress Notification ──────────────────────────────

    @server.progress_notification()
    async def sdk_on_progress(progress_token, progress, total, message):
        mcp_server_manager.handle_progress_notification(
            {
                "progressToken": progress_token,
                "progress": progress,
                "total": total,
                "message": message,
            }
        )

    # ── Logging Level ───────────────────────────────────────

    @server.set_logging_level()
    async def sdk_set_logging_level(level):
        _set_log_level(str(level))

    # ── Init & Run ──────────────────────────────────────────

    from mcp.types import ServerCapabilities

    init_opts = InitializationOptions(
        server_name="AgentMesh",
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
        run_task = asyncio.create_task(server.run(read_stream, write_stream, init_opts, raise_exceptions=False))
        shutdown_task = asyncio.create_task(shutdown.wait())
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
    resolved_mode = mode or os.environ.get("MCP_STDIO_MODE", "agentmesh").lower()
    if resolved_mode == "sdk":
        await run_stdio_sdk()
    else:
        await run_stdio_agentmesh()


def main(mode: str | None = None, log_level: str = "INFO") -> None:
    asyncio.run(run_stdio(mode=mode, log_level=log_level))


if __name__ == "__main__":
    main()
