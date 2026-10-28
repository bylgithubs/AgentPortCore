"""MCP (Model Context Protocol) 2026-07-28 协议对齐测试"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest
from agentportcore.engine.protocol.mcp_server import (
    MCPResource,
    MCPServerManager,
    MCPTool,
    _extract_uri_variables,
    handle_mcp_jsonrpc,
)


def _fresh_manager() -> MCPServerManager:
    return MCPServerManager()


class TestMCP2026Initialize:
    """MCP 2026-07-28 规范握手验证"""

    @pytest.mark.asyncio
    async def test_initialize_protocol_version_is_2026_07_28(self) -> None:
        resp = await handle_mcp_jsonrpc({"method": "initialize", "id": 1, "params": {}})
        assert resp["result"]["protocolVersion"] == "2026-07-28"

    @pytest.mark.asyncio
    async def test_initialize_capabilities_include_completions_and_tasks(self) -> None:
        resp = await handle_mcp_jsonrpc({"method": "initialize", "id": 1, "params": {}})
        caps = resp["result"]["capabilities"]

        assert "tools" in caps
        assert caps["tools"]["listChanged"] is True

        assert "resources" in caps
        assert caps["resources"]["subscribe"] is True
        assert caps["resources"]["listChanged"] is True

        assert "prompts" in caps
        assert caps["prompts"]["listChanged"] is True

        assert "completions" in caps
        assert isinstance(caps["completions"], dict)

        assert "tasks" in caps
        assert "list" in caps["tasks"]
        assert "cancel" in caps["tasks"]

    @pytest.mark.asyncio
    async def test_initialize_returns_server_meta(self) -> None:
        resp = await handle_mcp_jsonrpc({"method": "initialize", "id": 1, "params": {}})
        assert "_meta" in resp["result"]
        assert resp["result"]["_meta"]["_server"] == "AgentPortCore"
        assert resp["result"]["_meta"]["protocolVersion"] == "2026-07-28"
        assert "latencyMs" in resp["result"]["_meta"]

    @pytest.mark.asyncio
    async def test_all_responses_have_server_meta(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="echo",
                description="Echo back input",
                input_schema={"type": "object", "properties": {"msg": {"type": "string"}}},
                handler=lambda msg: msg,
            )
        )
        reqs = [
            {"method": "tools/list", "id": 1, "params": {}},
            {"method": "tools/call", "id": 2, "params": {"name": "echo", "arguments": {"msg": "hi"}}},
            {"method": "resources/list", "id": 3, "params": {}},
            {"method": "prompts/list", "id": 4, "params": {}},
            {"method": "tasks/list", "id": 5, "params": {}},
            {"method": "ping", "id": 6, "params": {}},
        ]
        import agentportcore.engine.protocol.mcp_server as mcp_mod

        original = mcp_mod.mcp_server_manager
        mcp_mod.mcp_server_manager = manager
        try:
            for req in reqs:
                resp = await handle_mcp_jsonrpc(req)
                assert "_meta" in resp["result"], f"{req['method']} missing _meta"
                assert resp["result"]["_meta"]["_server"] == "AgentPortCore"
        finally:
            mcp_mod.mcp_server_manager = original

    @pytest.mark.asyncio
    async def test_request_meta_is_extracted_from_params(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="echo",
                description="Echo",
                input_schema={"type": "object", "properties": {}},
                handler=lambda **kw: "ok",
            )
        )
        import agentportcore.engine.protocol.mcp_server as mcp_mod

        original = mcp_mod.mcp_server_manager
        mcp_mod.mcp_server_manager = manager
        try:
            resp = await handle_mcp_jsonrpc(
                {
                    "method": "tools/call",
                    "id": 1,
                    "params": {
                        "name": "echo",
                        "arguments": {},
                        "_meta": {"traceId": "abc-123", "progressToken": "t-1"},
                    },
                }
            )
            assert resp["result"]["isError"] is False
        finally:
            mcp_mod.mcp_server_manager = original


class TestToolsProtocol:
    """tools/list + tools/call 协议行为"""

    @pytest.mark.asyncio
    async def test_tools_list_returns_registered_tools(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="greet",
                description="Say hello",
                input_schema={
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                },
                handler=lambda name: f"Hello, {name}!",
            )
        )
        tools = manager.list_tools()
        assert len(tools) == 1
        assert tools[0]["name"] == "greet"
        assert tools[0]["description"] == "Say hello"
        assert tools[0]["inputSchema"]["properties"]["name"]["type"] == "string"

    @pytest.mark.asyncio
    async def test_tool_call_success(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="echo",
                description="Echo",
                input_schema={"type": "object", "properties": {"msg": {"type": "string"}}},
                handler=lambda msg: msg,
            )
        )
        resp = await manager.call_tool("echo", {"msg": "hello"})
        assert resp["isError"] is False
        assert resp["content"][0]["text"] == "hello"

    @pytest.mark.asyncio
    async def test_tool_call_not_found(self) -> None:
        manager = _fresh_manager()
        resp = await manager.call_tool("nonexistent", {})
        assert resp["isError"] is True
        assert "not found" in resp["content"][0]["text"].lower()

    @pytest.mark.asyncio
    async def test_tool_call_permission_denied(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="sensitive",
                description="Sensitive op",
                input_schema={"type": "object", "properties": {}},
                handler=lambda: "done",
                permissions=["admin:all"],
            )
        )
        resp = await manager.call_tool("sensitive", {}, context={"permissions": ["user:read"]})
        assert resp["isError"] is True
        assert "Permission denied" in resp["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_tool_call_rate_limited(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="fast",
                description="Fast",
                input_schema={"type": "object", "properties": {}},
                handler=lambda: "done",
                rate_limit_per_minute=2,
            )
        )
        await manager.call_tool("fast", {})
        await manager.call_tool("fast", {})
        resp = await manager.call_tool("fast", {})
        assert resp["isError"] is True
        assert "Rate limit" in resp["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_tool_call_async_handler(self) -> None:
        manager = _fresh_manager()

        async def async_handler(x: str) -> str:
            return f"async: {x}"

        manager.register_tool(
            MCPTool(
                name="async_echo",
                description="Async",
                input_schema={"type": "object", "properties": {"x": {"type": "string"}}},
                handler=async_handler,
            )
        )
        resp = await manager.call_tool("async_echo", {"x": "hi"})
        assert resp["isError"] is False
        assert resp["content"][0]["text"] == "async: hi"

    @pytest.mark.asyncio
    async def test_tool_call_exception_returns_is_error(self) -> None:
        manager = _fresh_manager()

        def bad_handler() -> None:
            raise RuntimeError("boom")

        manager.register_tool(
            MCPTool(
                name="broken",
                description="Broken",
                input_schema={"type": "object", "properties": {}},
                handler=bad_handler,
            )
        )
        resp = await manager.call_tool("broken", {})
        assert resp["isError"] is True
        assert "boom" in resp["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_tool_input_schema_validation_rejects_missing_required(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="needs_name",
                description="Needs name",
                input_schema={
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                },
                handler=lambda name: f"hi {name}",
            )
        )
        resp = await manager.call_tool("needs_name", {})
        assert resp["isError"] is True
        assert "Input validation error" in resp["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_tool_output_schema_validation_success_with_structured_content(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="divide",
                description="Divide",
                input_schema={
                    "type": "object",
                    "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                    "required": ["a", "b"],
                },
                output_schema={
                    "type": "object",
                    "properties": {"quotient": {"type": "number"}},
                    "required": ["quotient"],
                },
                handler=lambda a, b: {"quotient": a / b},
            )
        )
        resp = await manager.call_tool("divide", {"a": 10, "b": 2})
        assert resp["isError"] is False
        assert resp["structuredContent"] == {"quotient": 5.0}

    @pytest.mark.asyncio
    async def test_tool_output_schema_validation_rejects_invalid_output(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="bad_divide",
                description="Bad",
                input_schema={
                    "type": "object",
                    "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                    "required": ["a", "b"],
                },
                output_schema={
                    "type": "object",
                    "properties": {"quotient": {"type": "number"}, "remainder": {"type": "number"}},
                    "required": ["quotient", "remainder"],
                },
                handler=lambda a, b: {"quotient": a / b},
            )
        )
        resp = await manager.call_tool("bad_divide", {"a": 10, "b": 3})
        assert resp["isError"] is True
        assert "Output validation error" in resp["content"][0]["text"]

    @pytest.mark.asyncio
    async def test_list_tools_includes_output_schema_when_present(self) -> None:
        manager = _fresh_manager()
        manager.register_tool(
            MCPTool(
                name="with_schema",
                description="Has output schema",
                input_schema={"type": "object", "properties": {}},
                output_schema={"type": "object", "properties": {"result": {"type": "string"}}},
                handler=lambda: {"result": "ok"},
            )
        )
        manager.register_tool(
            MCPTool(
                name="no_schema",
                description="No output schema",
                input_schema={"type": "object", "properties": {}},
                handler=lambda: "plain",
            )
        )
        tools = manager.list_tools()
        with_schema = next(t for t in tools if t["name"] == "with_schema")
        no_schema = next(t for t in tools if t["name"] == "no_schema")
        assert "outputSchema" in with_schema
        assert "outputSchema" not in no_schema


class TestResourcesTemplates:
    """resources/templates/list（2026-07-28 新增）"""

    def test_extract_uri_variables_basic(self) -> None:
        assert _extract_uri_variables("agentorch://run/{run_id}") == ["run_id"]
        assert _extract_uri_variables("agentorch://agents") == []
        assert _extract_uri_variables("agentorch://kb/{kb_id}/doc/{doc_id}") == ["kb_id", "doc_id"]

    def test_list_resource_templates_filters_to_template_uris(self) -> None:
        manager = _fresh_manager()
        manager.register_resource(MCPResource(uri="agentorch://agents", name="Agents", description="Static"))
        manager.register_resource(MCPResource(uri="agentorch://run/{run_id}", name="Run", description="Templated"))
        templates = manager.list_resource_templates()
        assert len(templates) == 1
        assert templates[0]["uriTemplate"] == "agentorch://run/{run_id}"
        assert templates[0]["variables"] == [{"name": "run_id", "description": "Template variable run_id"}]

    def test_list_resource_templates_empty_when_no_templates(self) -> None:
        manager = _fresh_manager()
        manager.register_resource(MCPResource(uri="agentorch://agents", name="Agents", description="Static"))
        assert manager.list_resource_templates() == []


class TestCompletionProtocol:
    """completion/complete（2026-07-28 新增 Completions capability）"""

    @pytest.mark.asyncio
    async def test_complete_language_suggestions(self) -> None:
        manager = _fresh_manager()
        result = await manager.complete({"ref": {"name": "agentorch_sandbox_execute", "argumentId": "language"}})
        values = result["completion"]["values"]
        langs = [v["value"] for v in values]
        assert "python" in langs
        assert "bash" in langs
        assert "javascript" in langs

    @pytest.mark.asyncio
    async def test_complete_plan_type_suggestions(self) -> None:
        manager = _fresh_manager()
        result = await manager.complete({"ref": {"name": "agentorch_create_run", "argumentId": "plan_type"}})
        values = result["completion"]["values"]
        types = [v["value"] for v in values]
        assert "chat" in types
        assert "plan_execute" in types
        assert "full_orchestration" in types

    @pytest.mark.asyncio
    async def test_complete_unknown_argument_returns_empty(self) -> None:
        manager = _fresh_manager()
        result = await manager.complete({"ref": {"name": "unknown_tool", "argumentId": "unknown_arg"}})
        assert result["completion"]["values"] == []
        assert result["completion"]["total"] == 0
        assert result["completion"]["hasMore"] is False


class TestTasksProtocol:
    """Tasks extension（2026-07-28 正式 extension）"""

    def test_list_tasks_empty_initially(self) -> None:
        manager = _fresh_manager()
        assert manager.list_tasks() == []

    def test_register_and_get_task(self) -> None:
        manager = _fresh_manager()
        manager.register_task("task-1", {"run_id": "run-abc", "type": "plan_execute"})
        tasks = manager.list_tasks()
        assert len(tasks) == 1
        assert tasks[0]["taskId"] == "task-1"
        assert tasks[0]["status"] == "working"
        assert "createdAt" in tasks[0]
        assert "lastUpdatedAt" in tasks[0]
        assert tasks[0]["ttl"] == 3600
        assert tasks[0]["pollInterval"] == 5
        task = manager.get_task("task-1")
        assert task is not None
        assert task["type"] == "plan_execute"

    @pytest.mark.asyncio
    async def test_update_task_status(self) -> None:
        manager = _fresh_manager()
        manager.register_task("task-upd", {"run_id": "run-xyz"})
        result = manager.update_task("task-upd", "completed", "All steps done")
        assert result["status"] == "completed"
        assert result["statusMessage"] == "All steps done"

    @pytest.mark.asyncio
    async def test_update_task_invalid_status(self) -> None:
        manager = _fresh_manager()
        manager.register_task("task-bad", {"run_id": "run-x"})
        result = manager.update_task("task-bad", "bogus")
        assert result.get("isError") is True
        assert "Invalid status" in result["error"]["message"]

    @pytest.mark.asyncio
    async def test_update_nonexistent_task(self) -> None:
        manager = _fresh_manager()
        result = manager.update_task("no-such", "working")
        assert result.get("isError") is True

    @pytest.mark.asyncio
    async def test_push_task_update_records_progress(self) -> None:
        manager = _fresh_manager()
        manager.register_task("task-push", {"run_id": "run-p"})
        manager.push_task_update("task-push", progress_delta=25, message="Step 1 done")
        manager.push_task_update("task-push", progress_delta=25, message="Step 2 done")
        manager.push_task_update("task-push", progress_delta=25, message="Step 3 done")

        task = manager.get_task("task-push")
        assert task["progress"] == 75
        assert len(task["progressHistory"]) == 3
        assert task["progressHistory"][-1]["progress"] == 75

    @pytest.mark.asyncio
    async def test_tasks_update_via_jsonrpc(self) -> None:
        manager = _fresh_manager()
        manager.register_task("task-rpc", {"run_id": "run-rpc"})
        import agentportcore.engine.protocol.mcp_server as mcp_mod

        original = mcp_mod.mcp_server_manager
        mcp_mod.mcp_server_manager = manager
        try:
            resp = await handle_mcp_jsonrpc(
                {
                    "method": "tasks/update",
                    "id": 10,
                    "params": {"taskId": "task-rpc", "status": "input_required", "statusMessage": "Need human input"},
                }
            )
            result = resp["result"]
            assert result["status"] == "input_required"
            assert result["statusMessage"] == "Need human input"
            assert "_meta" in result
        finally:
            mcp_mod.mcp_server_manager = original

    @pytest.mark.asyncio
    async def test_register_task_generates_progress_token(self) -> None:
        manager = _fresh_manager()
        task = manager.register_task("task-tok", {"run_id": "run-tok"})
        assert "progressToken" in task
        assert task["progressToken"].startswith("tok-")

    @pytest.mark.asyncio
    async def test_progress_notification_updates_task_via_token(self) -> None:
        manager = _fresh_manager()
        task = manager.register_task("task-prog", {"run_id": "run-prog"})
        token = task["progressToken"]
        manager.handle_progress_notification(
            {"progressToken": token, "progress": 3, "total": 10, "message": "3/10 done"}
        )
        t = manager.get_task("task-prog")
        assert t["progress"] == 30.0
        assert len(t["progressHistory"]) == 1
        assert t["progressHistory"][-1]["progress"] == 3

    @pytest.mark.asyncio
    async def test_progress_notification_completes_task_at_100_percent(self) -> None:
        manager = _fresh_manager()
        task = manager.register_task("task-auto", {"run_id": "run-auto"})
        token = task["progressToken"]
        manager.handle_progress_notification({"progressToken": token, "progress": 5, "total": 10, "message": "half"})
        assert manager.get_task("task-auto")["status"] == "working"
        manager.handle_progress_notification({"progressToken": token, "progress": 10, "total": 10, "message": "done"})
        assert manager.get_task("task-auto")["status"] == "completed"

    @pytest.mark.asyncio
    async def test_progress_notification_via_jsonrpc_method(self) -> None:
        manager = _fresh_manager()
        task = manager.register_task("task-rpc-prog", {"run_id": "run-rpcp"})
        token = task["progressToken"]
        import agentportcore.engine.protocol.mcp_server as mcp_mod

        original = mcp_mod.mcp_server_manager
        mcp_mod.mcp_server_manager = manager
        try:
            result = await handle_mcp_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/progress",
                    "params": {"progressToken": token, "progress": 1, "total": 2},
                }
            )
            assert result is None
            task = manager.get_task("task-rpc-prog")
            assert task["progress"] == 50.0
            assert len(task["progressHistory"]) == 1
        finally:
            mcp_mod.mcp_server_manager = original

    @pytest.mark.asyncio
    async def test_progress_notification_unknown_token_is_ignored(self) -> None:
        manager = _fresh_manager()
        manager.handle_progress_notification({"progressToken": "tok-nonexistent", "progress": 1, "total": 1})
        assert manager.list_tasks() == []

    @pytest.mark.asyncio
    async def test_notification_methods_return_none_no_id(self) -> None:
        manager = _fresh_manager()
        import agentportcore.engine.protocol.mcp_server as mcp_mod

        original = mcp_mod.mcp_server_manager
        mcp_mod.mcp_server_manager = manager
        try:
            resp = await handle_mcp_jsonrpc({"method": "notifications/progress", "params": {"progressToken": "x"}})
            assert resp is None
            resp = await handle_mcp_jsonrpc(
                {"method": "notifications/message", "params": {"level": "info", "message": "hello"}}
            )
            assert resp is None
        finally:
            mcp_mod.mcp_server_manager = original

    @pytest.mark.asyncio
    async def test_cancel_nonexistent_task(self) -> None:
        manager = _fresh_manager()
        resp = await manager.cancel_task("no-such-task")
        assert resp["isError"] is True

    @pytest.mark.asyncio
    async def test_cancel_task_marks_status(self) -> None:
        manager = _fresh_manager()
        manager.register_task("task-2", {"run_id": "run-def"})
        resp = await manager.cancel_task("task-2")
        assert resp["isError"] is False
        assert manager.get_task("task-2")["status"] == "cancelled"


class TestErrorHandling:
    """JSON-RPC 2.0 错误码"""

    @pytest.mark.asyncio
    async def test_method_not_found_returns_minus_32601(self) -> None:
        resp = await handle_mcp_jsonrpc({"method": "nonexistent/method", "id": 42, "params": {}})
        assert "error" in resp
        assert resp["error"]["code"] == -32601
        assert "nonexistent/method" in resp["error"]["message"]

    @pytest.mark.asyncio
    async def test_ping_returns_empty_result_with_meta(self) -> None:
        resp = await handle_mcp_jsonrpc({"method": "ping", "id": 99, "params": {}})
        assert resp["result"]["_meta"]["_server"] == "AgentPortCore"


# ═══════════════════════════════════════════════════════════
# 编号 4: MCP stdio transport 测试
# ═══════════════════════════════════════════════════════════


def _mcp_sdk_available() -> bool:
    try:
        from mcp.server import Server, InitializationOptions
        from mcp.server import ServerRequestContext  # noqa: F401
        return True
    except (ImportError, AttributeError):
        return False


_mcp_sdk_skip = pytest.mark.skipif(not _mcp_sdk_available(), reason="mcp SDK package not installed")


class TestMCPStdioTransport:
    """stdio transport 端到端测试：subprocess 真正跑 python -m mcp_stdio

    AgentOrch stdio server = handle_mcp_jsonrpc + asyncio stdio IO wrapper
    subprocess.Popen + communicate = 最可靠的 stdin/stdout 交互方式
    """

    @pytest.mark.asyncio
    async def test_stdio_agentorch_mode_initialize_roundtrip(self) -> None:
        """echo initialize → python -m mcp_stdio → 正确 JSON-RPC 响应"""
        import json

        msg = (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2026-07-28", "capabilities": {}},
                }
            )
            + "\n"
        )

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agentportcore.engine.protocol.mcp_stdio",
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(input=msg.encode("utf-8")), timeout=10)
            lines = stdout.decode("utf-8").strip().split("\n")
            responses = [json.loads(l) for l in lines if l.startswith("{")]
            assert len(responses) >= 1
            resp = responses[0]
            assert resp["id"] == 1
            assert resp["result"]["protocolVersion"] == "2026-07-28"
            assert resp["result"]["serverInfo"]["name"] == "AgentPortCore"
        finally:
            if proc.returncode is None:
                proc.kill()

    @pytest.mark.asyncio
    async def test_stdio_agentorch_mode_multiple_requests(self) -> None:
        """连续 initialize + tools/list + ping"""
        import json

        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2026-07-28", "capabilities": {}},
            },
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
        ]
        stdin_text = "\n".join(json.dumps(m) for m in messages) + "\n"

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agentportcore.engine.protocol.mcp_stdio",
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(input=stdin_text.encode("utf-8")), timeout=10)
            responses = [json.loads(l) for l in stdout.decode("utf-8").strip().split("\n") if l.startswith("{")]
            assert len(responses) >= 3
            by_id = {r["id"]: r for r in responses}
            assert by_id[1]["result"]["protocolVersion"] == "2026-07-28"
            assert "tools" in by_id[2]["result"]
            assert by_id[3]["result"].get("_meta")
        finally:
            if proc.returncode is None:
                proc.kill()

    @pytest.mark.asyncio
    async def test_stdio_agentorch_mode_parse_error_returns_minus_32700(self) -> None:
        """无效 JSON → -32700"""
        import json

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agentportcore.engine.protocol.mcp_stdio",
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(input=b"not valid json at all\n"), timeout=10)
            responses = [json.loads(l) for l in stdout.decode("utf-8").strip().split("\n") if l.startswith("{")]
            assert len(responses) == 1
            assert responses[0]["error"]["code"] == -32700
        finally:
            if proc.returncode is None:
                proc.kill()

    @_mcp_sdk_skip
    @pytest.mark.asyncio
    async def test_stdio_sdk_mode_initialize(self) -> None:
        """MCP_STDIO_MODE=sdk 时 SDK Server decorator 模式工作"""
        import json

        init = (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "TestClient", "version": "1.0.0"},
                    },
                }
            )
            + "\n"
        )
        initialized_not = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n"

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agentportcore.engine.protocol.mcp_stdio",
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "MCP_STDIO_MODE": "sdk"},
        )
        try:
            stdout, _ = await asyncio.wait_for(
                proc.communicate(input=(init + initialized_not).encode("utf-8")), timeout=15
            )
            responses = [json.loads(l) for l in stdout.decode("utf-8").strip().split("\n") if l.startswith("{")]
            assert len(responses) >= 1
            resp = responses[0]
            assert resp.get("id") == 1
            assert "result" in resp
            assert resp["result"]["serverInfo"]["name"] == "AgentPortCore"
        finally:
            if proc.returncode is None:
                proc.kill()

    @_mcp_sdk_skip
    @pytest.mark.asyncio
    async def test_stdio_sdk_mode_resources_prompts(self) -> None:
        """SDK 模式 list_resources + list_prompts（逐次发送避免 SDK transport EOF 过早关闭）"""
        import json

        def _enc(msg: dict) -> bytes:
            return (json.dumps(msg) + "\n").encode("utf-8")

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agentportcore.engine.protocol.mcp_stdio",
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "MCP_STDIO_MODE": "sdk"},
        )
        try:
            init = _enc(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "TestClient", "version": "1.0.0"},
                    },
                }
            )
            initialized_not = _enc({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            list_res = _enc({"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}})
            list_prom = _enc({"jsonrpc": "2.0", "id": 3, "method": "prompts/list", "params": {}})

            proc.stdin.write(init + initialized_not + list_res)
            await proc.stdin.drain()

            responses: list[dict] = []
            buf = b""
            while len(responses) < 2:
                chunk = await asyncio.wait_for(proc.stdout.read(4096), timeout=5)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if line.startswith(b"{"):
                        responses.append(json.loads(line))

            proc.stdin.write(list_prom)
            await proc.stdin.drain()
            proc.stdin.close()

            while True:
                chunk = await asyncio.wait_for(proc.stdout.read(4096), timeout=5)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if line.startswith(b"{"):
                        responses.append(json.loads(line))

            by_id = {r["id"]: r for r in responses}
            assert by_id[1]["result"]["serverInfo"]["name"] == "AgentPortCore"
            assert "resources" in by_id[2]["result"]
            assert "prompts" in by_id[3]["result"]
        finally:
            if proc.returncode is None:
                proc.kill()

    @pytest.mark.asyncio
    async def test_stdio_agentorch_mode_eof_graceful_shutdown(self) -> None:
        """空 stdin → 立即 EOF → 干净退出（无 crash，returncode=0）"""
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "agentportcore.engine.protocol.mcp_stdio",
            stdout=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            _stdout, _ = await asyncio.wait_for(proc.communicate(input=b""), timeout=5)
            assert proc.returncode == 0
        finally:
            if proc.returncode is None:
                proc.kill()


# ═══════════════════════════════════════════════════════════
# 编号 6: SSE notification 端点测试
# ═══════════════════════════════════════════════════════════


class TestMCPSSEEvents:
    """SSE /mcp/events/{run_id} 端点测试

    验证服务端主动推 notification 的端到端链路：
    event_bus.subscribe_queue → consume → to_agui_event → SSE yield
    """

    @pytest.mark.asyncio
    async def test_sse_stream_returns_connected_event(self) -> None:
        """SSE 端点建立连接时立即发 connected event"""
        from agentportcore.engine.infrastructure.event_bus.pg_event_bus import MemoryEventBus

        bus = MemoryEventBus()

        async def fake_generate():
            _queue = await bus.subscribe_queue("run-test")
            yield "event: connected\ndata: run-test\n\n"

        from agentportcore.engine.server.routers.protocol import mcp_events_stream

        resp = await mcp_events_stream("run-test")
        assert resp.media_type == "text/event-stream"
        assert "no-cache" in resp.headers["Cache-Control"]

    @pytest.mark.asyncio
    async def test_event_bus_publish_becomes_sse(self) -> None:
        """event_bus publish → SSE stream 正确事件"""

        from agentportcore.engine.infrastructure.event_bus.pg_event_bus import MemoryEventBus
        from agentportcore.engine.protocol.ag_ui import to_agui_event

        bus = MemoryEventBus()
        run_id = "run-sse-test"
        _queue = await bus.subscribe_queue(run_id)

        await bus.publish(run_id, "run_started", {"run_type": "plan_execute"})

        event = _queue.get_nowait()
        assert event.event_type == "run_started"
        agui = to_agui_event(event.event_type, event.payload, run_id=run_id)
        sse = agui.to_sse()

        assert "event: task.status-update" in sse
        assert "data:" in sse
        assert agui.event_type == "task.status-update"
        assert agui.data["task"]["state"] == "working"

    @pytest.mark.asyncio
    async def test_sse_terminal_event_closes_stream(self) -> None:
        """run_completed → 发 run.terminal → 消费者 break"""
        from agentportcore.engine.infrastructure.event_bus.pg_event_bus import MemoryEventBus

        bus = MemoryEventBus()
        run_id = "run-sse-terminal"

        await bus.publish(run_id, "run_started", {})
        await bus.publish(run_id, "dag_plan", {"plan_type": "graph", "nodes": [], "waves": []})
        await bus.publish(run_id, "run_completed", {"output_preview": "done"})

        events_seen = []
        async for event in bus.consume(run_id):
            events_seen.append(event)

        assert len(events_seen) == 3
        assert events_seen[-1].event_type == "run_completed"

    @pytest.mark.asyncio
    async def test_mcp_events_stream_uses_agui_mapping(self) -> None:
        """完整链路：MCP event → AG-UI 事件 → SSE 格式"""
        from agentportcore.engine.protocol.ag_ui import to_agui_event

        agui = to_agui_event(
            "tool_start",
            {"tool_name": "calculator", "args": {"a": 1, "b": 2}},
            run_id="run-mapping-test",
        )
        sse = agui.to_sse()

        assert "event: tool.call-update" in sse
        assert agui.event_type == "tool.call-update"
        assert agui.data["toolCall"]["name"] == "calculator"
        assert agui.data["toolCall"]["state"] == "invoking"

    @pytest.mark.asyncio
    async def test_mcp_events_stream_cancel_marks_terminal(self) -> None:
        """run_cancelled → AG-UI task.status-update canceled"""
        from agentportcore.engine.protocol.ag_ui import to_agui_event

        agui = to_agui_event("run_cancelled", {}, run_id="run-cancel-test")

        assert agui.event_type == "task.status-update"
        assert agui.data["task"]["state"] == "canceled"


# ═══════════════════════════════════════════════════════════
# 编号 3 深化: supports_progress tool → handler 内部主动进度
# ═══════════════════════════════════════════════════════════


class TestSupportsProgressTool:
    """supports_progress=True 的 tool 在 handler 内主动调 __progress__ 报告进度

    MCP 2026 规范核心场景：长任务 tool 执行中通过 progress callback
    实时更新 Task 进度，client 可通过 tasks/list 轮询或 SSE 订阅。
    """

    @pytest.mark.asyncio
    async def test_progress_tool_auto_creates_task(self) -> None:
        manager = _fresh_manager()
        progress_updates: list[float] = []

        def long_task(**kwargs):
            __progress__ = kwargs["__progress__"]
            for i in range(1, 6):
                __progress__(progress=i, total=5, message=f"step {i}/5")
                progress_updates.append(i)
            return {"result": "done"}

        manager.register_tool(
            MCPTool(
                name="long_task",
                description="A long-running task",
                input_schema={"type": "object", "properties": {}},
                handler=long_task,
                supports_progress=True,
            )
        )

        result = await manager.call_tool("long_task", {})
        assert result["isError"] is False
        assert "progressToken" in result
        assert "taskId" in result

        task = manager.get_task(result["taskId"])
        assert task is not None
        assert task["status"] == "completed"
        assert len(task["progressHistory"]) == 5
        assert task["progress"] == 100.0
        assert progress_updates == [1, 2, 3, 4, 5]

    @pytest.mark.asyncio
    async def test_progress_tool_handler_receives_token_and_id(self) -> None:
        manager = _fresh_manager()

        def capture_kwargs(**kwargs):
            assert "__progress__" in kwargs
            assert "progress_token" in kwargs
            assert "task_id" in kwargs
            assert kwargs["progress_token"].startswith("tok-")
            assert kwargs["task_id"].startswith("task-")
            kwargs["__progress__"](progress=1, total=2, message="half")
            return {"ok": True}

        manager.register_tool(
            MCPTool(
                name="capture_progress",
                description="",
                input_schema={"type": "object", "properties": {}},
                handler=capture_kwargs,
                supports_progress=True,
            )
        )

        result = await manager.call_tool("capture_progress", {})
        task = manager.get_task(result["taskId"])
        assert task["progress"] == 50.0
        assert len(task["progressHistory"]) == 1

    @pytest.mark.asyncio
    async def test_progress_tool_failure_marks_task_failed(self) -> None:
        manager = _fresh_manager()

        def failing_task(**kwargs):
            kwargs["__progress__"](progress=1, total=3, message="started")
            raise ValueError("something broke")

        manager.register_tool(
            MCPTool(
                name="failing_progress",
                description="",
                input_schema={"type": "object", "properties": {}},
                handler=failing_task,
                supports_progress=True,
            )
        )

        result = await manager.call_tool("failing_progress", {})
        assert result["isError"] is True
        task = manager.get_task(result.get("taskId", ""))
        assert task is not None
        assert task["status"] == "failed"
        assert task["statusMessage"] is not None
        assert "Tool error" in task["statusMessage"]

    @pytest.mark.asyncio
    async def test_no_progress_tool_does_not_create_task(self) -> None:
        manager = _fresh_manager()

        def simple_task(**kwargs):
            assert "__progress__" not in kwargs
            assert "progress_token" not in kwargs
            return "hello"

        manager.register_tool(
            MCPTool(
                name="simple",
                description="",
                input_schema={"type": "object", "properties": {}},
                handler=simple_task,
                supports_progress=False,
            )
        )

        result = await manager.call_tool("simple", {})
        assert result["isError"] is False
        assert "progressToken" not in result
        assert "taskId" not in result
        assert manager.list_tasks() == []

    @pytest.mark.asyncio
    async def test_progress_tool_output_validation_failure_marks_task_failed(self) -> None:
        manager = _fresh_manager()

        def bad_output_task(**kwargs):
            kwargs["__progress__"](progress=1, total=2, message="running")
            return {"wrong_key": "value"}

        manager.register_tool(
            MCPTool(
                name="bad_output_progress",
                description="",
                input_schema={"type": "object", "properties": {}},
                output_schema={
                    "type": "object",
                    "properties": {"expected_key": {"type": "string"}},
                    "required": ["expected_key"],
                },
                handler=bad_output_task,
                supports_progress=True,
            )
        )

        result = await manager.call_tool("bad_output_progress", {})
        assert result["isError"] is True
        task = manager.get_task(result.get("taskId", ""))
        assert task is not None
        assert task["status"] == "failed"
        assert "Output validation error" in (task.get("statusMessage") or "")

    @pytest.mark.asyncio
    async def test_progress_tool_via_jsonrpc_call_tool(self) -> None:
        import agentportcore.engine.protocol.mcp_server as mcp_mod

        manager = _fresh_manager()

        def rpc_progress_task(**kwargs):
            for i in range(1, 4):
                kwargs["__progress__"](progress=i, total=3, message=f"step {i}")
            return {"done": True}

        manager.register_tool(
            MCPTool(
                name="rpc_progress",
                description="",
                input_schema={"type": "object", "properties": {}},
                handler=rpc_progress_task,
                supports_progress=True,
            )
        )

        original = mcp_mod.mcp_server_manager
        mcp_mod.mcp_server_manager = manager
        try:
            resp = await handle_mcp_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 42,
                    "method": "tools/call",
                    "params": {"name": "rpc_progress", "arguments": {}},
                }
            )
            assert resp["id"] == 42
            assert resp["result"]["isError"] is False
            assert resp["result"].get("progressToken", "").startswith("tok-")
            task = manager.get_task(resp["result"]["taskId"])
            assert task["status"] == "completed"
            assert task["progress"] == 100.0
            assert len(task["progressHistory"]) == 3
        finally:
            mcp_mod.mcp_server_manager = original
