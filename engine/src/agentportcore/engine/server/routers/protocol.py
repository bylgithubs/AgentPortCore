from __future__ import annotations

import asyncio

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.server.routers._shared import _err
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger

router = APIRouter(tags=["protocol"])


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(request: Request):
    """MCP JSON-RPC 2.0 端点（Streamable HTTP 传输）

    支持 MCP v2025-03-26 协议：
      initialize, tools/list, tools/call, resources/list, resources/read,
      prompts/list, prompts/get, ping
    """
    settings = get_settings()
    if not settings.mcp_enabled:
        return _err("MCP_DISABLED", "MCP server is disabled", status=503)

    try:
        body = await request.json()
    except Exception:
        return _err("INVALID_JSON", "Request body must be valid JSON-RPC", status=400)

    context = {"permissions": ["*"], "uid": request.headers.get("x-user-uid", "mcp-user")}
    from agentportcore.engine.protocol.mcp_server import handle_mcp_jsonrpc

    result = await handle_mcp_jsonrpc(body, context=context)
    return JSONResponse(content=result)


@router.get("/mcp/tools")
async def mcp_tools_list():
    from agentportcore.engine.protocol.mcp_server import mcp_server_manager

    return JSONResponse(content={"tools": mcp_server_manager.list_tools()})


@router.get("/mcp/resources")
async def mcp_resources_list():
    from agentportcore.engine.protocol.mcp_server import mcp_server_manager

    return JSONResponse(content={"resources": mcp_server_manager.list_resources()})


@router.get("/mcp/prompts")
async def mcp_prompts_list():
    from agentportcore.engine.protocol.mcp_server import mcp_server_manager

    return JSONResponse(content={"prompts": mcp_server_manager.list_prompts()})


# ═══════════════════════════════════════════════════════════
# A2A (Agent-to-Agent) 端点 — v1.0 JSON-RPC
# ═══════════════════════════════════════════════════════════


@router.get("/a2a/.well-known/agent.json")
async def a2a_discovery():
    """A2A Agent Card 发现端点（标准路径）

    返回 AgentPortCore 平台作为 A2A Agent 时的完整 Agent Card，
    所有内置 Agent 作为 skills 暴露。
    """
    from agentportcore.engine.protocol.a2a import a2a_service

    base = f"http://{get_settings().app_host}:{get_settings().app_port}"

    if not a2a_service._agent_cards:
        try:
            from agentportcore.engine.agents.registry import register_builtin_agents
            from agentportcore.engine.application.deps import logger

            register_builtin_agents()
            a2a_service.configure(logger=logger)
            a2a_service.build_internal_agent_cards(base)
        except Exception:
            pass

    return JSONResponse(
        content={
            "name": "AgentPortCore",
            "description": "Multi-agent orchestration platform with DAG planning and execution",
            "endpoint": f"{base}/a2a",
            "version": "1.1.0",
            "protocolVersion": "2026-03-26",
            "authentication": {},
            "skills": [
                {
                    "id": card.name,
                    "name": card.name,
                    "description": card.description,
                    "inputModes": card.default_input_modes,
                    "outputModes": card.default_output_modes,
                    "tags": [s.tags for s in card.skills],
                }
                for card in a2a_service._agent_cards.values()
            ],
            "defaultInputModes": ["text/plain", "application/json"],
            "defaultOutputModes": ["text/plain", "application/json"],
            "vendor": {"name": "AgentPortCore"},
        }
    )


@router.post("/a2a")
async def a2a_jsonrpc_endpoint(request: Request):
    """A2A JSON-RPC 2.0 端点

    支持 A2A v1.0 方法：
      initialize, tasks/send, tasks/get, tasks/cancel, tasks/artifacts, ping
    """
    settings = get_settings()
    if not settings.a2a_enabled:
        return _err("A2A_DISABLED", "A2A service is disabled", status=503)

    try:
        body = await request.json()
    except Exception:
        return _err("INVALID_JSON", "Request body must be valid JSON-RPC", status=400)

    from agentportcore.engine.protocol.a2a import a2a_service

    result = await a2a_service.handle_jsonrpc(body)
    return JSONResponse(content=result)


@router.get("/a2a/agents")
async def a2a_list_agents():
    from agentportcore.engine.protocol.a2a import a2a_service

    return JSONResponse(content={"agents": a2a_service.list_agent_cards()})


@router.get("/a2a/tasks/{task_id}")
async def a2a_get_task(task_id: str):
    from agentportcore.engine.protocol.a2a import a2a_service

    task = a2a_service._tasks.get(task_id)
    if task is None:
        return _err("TASK_NOT_FOUND", f"task {task_id} not found", status=404)
    return JSONResponse(content=task.to_json())


@router.get("/a2a/tasks/{task_id}/events")
async def a2a_task_events(task_id: str):
    from agentportcore.engine.protocol.a2a import a2a_service

    async def event_stream():
        queue = await a2a_service.subscribe_task(task_id)
        try:
            while True:
                task = await queue.get()
                import json as _json
                yield f"event: task\ndata: {_json.dumps(task.to_json(), ensure_ascii=False)}\n\n"
                if task.status in ("completed", "failed", "cancelled", "canceled"):
                    break
        finally:
            await a2a_service.unsubscribe_task(task_id, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/a2a/tasks")
async def a2a_create_task(request: Request):
    """REST 风格的 A2A Task 创建端点.

    Body: {"agent": "骨架ID", "input": {"text": "..."}, "task_id": "可选"}
    等价于 JSONRPC tasks/send 方法.

    Returns: A2ATask JSON (包含 id, status, history)
    """
    from agentportcore.engine.protocol.a2a import a2a_service

    try:
        body = await request.json()
    except Exception:
        return _err("INVALID_JSON", "Request body must be valid JSON", status=400)

    agent_id = body.get("agent", "")
    input_data = body.get("input", {})

    if not agent_id:
        return _err("INVALID_PARAMS", "'agent' is required", status=400)

    params = {
        "id": body.get("task_id"),
        "agent": agent_id,
        "input": input_data,
    }
    result = await a2a_service._handle_task_send(params, None)

    if "error" in result:
        return JSONResponse(status_code=400, content=result["error"])
    return JSONResponse(content=result["result"])


@router.post("/a2a/tasks/{task_id}/cancel")
async def a2a_cancel_task(task_id: str):
    from agentportcore.engine.protocol.a2a import a2a_service

    result = await a2a_service._handle_task_cancel({"id": task_id}, None)
    if "error" in result:
        return JSONResponse(status_code=404, content=result["error"])
    return JSONResponse(content=result["result"])


# ═══════════════════════════════════════════════════════════
# MCP SSE Notification 端点（服务端主动推）
# ═══════════════════════════════════════════════════════════


@router.get("/mcp/events/{run_id}")
async def mcp_events_stream(run_id: str):
    """SSE 端点：服务端主动推 notifications/progress 给 MCP client

    外部 MCP client 连接此端点订阅 Run 进度。AgentPortCore Run executor
    在每次事件 publish 时，同时通过 event_bus subscribe_queue 把事件
    转发为 MCP notifications/progress 格式的 SSE 消息。

    MCP 2026-07-28 规范 Progress 通知方向：
    服务端 ──notifications/progress──► 客户端  （本轮新增，SSE 推）
    客户端 ──notifications/progress──► 服务端  （已完成，接收方向）
    """
    from agentportcore.engine.infrastructure.event_bus.pg_event_bus import event_bus
    from agentportcore.engine.protocol.ag_ui import to_agui_event

    queue = await event_bus.subscribe_queue(run_id)

    async def generate():
        try:
            yield f"event: connected\ndata: {run_id}\n\n"
            async for event in event_bus.consume(run_id):
                agui = to_agui_event(
                    event.event_type,
                    event.payload,
                    run_id=run_id,
                )
                sse = agui.to_sse()
                yield sse

                if event.event_type in ("run_completed", "run_failed", "run_cancelled"):
                    yield f"event: run.terminal\ndata: {run_id}\n\n"
                    break
        except asyncio.CancelledError:
            logger.debug(f"SSE client disconnected for run {run_id}")
        finally:
            await event_bus.unsubscribe(run_id, queue)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ═══════════════════════════════════════════════════════════
# AG-UI 标准事件流端点
# ═══════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════
# Phase 18-24 高级能力状态端点
# ═══════════════════════════════════════════════════════════


@router.get("/phase24/features")
async def phase24_features_status():
    """Phase 24: 返回 Phase 18-24 所有高级能力的开关状态.

    用于前端仪表盘展示当前部署启用了哪些高级功能.
    """
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()

    return JSONResponse(content={
        "phase18_self_reflection": {
            "enabled": getattr(s, "enable_reflection_loop", False),
            "confidence_threshold": getattr(s, "reflection_confidence_for_override", 0.7),
        },
        "phase19_plan_compiler": {
            "enabled": getattr(s, "enable_plan_compiler", False),
            "strict_mode": getattr(s, "plan_compiler_strict_mode", False),
        },
        "phase20_manifest_v2": {
            "enabled": getattr(s, "enable_manifest_v2_validation", False),
        },
        "phase21_capability_aware": {
            "enabled": getattr(s, "enable_capability_aware_replanner", False),
            "direct_handoff": getattr(s, "enable_direct_handoff", False),
        },
        "phase22_plan_tree": {
            "enabled": getattr(s, "enable_plan_tree", False),
        },
        "phase23_production_hardening": {
            "dag_chaos": getattr(s, "enable_dag_chaos", False),
            "cost_budget_allocator": getattr(s, "enable_cost_budget_allocator", False),
            "plan_regression_test": getattr(s, "enable_plan_regression_test", False),
        },
        "phase24_protocol_alignment": {
            "a2a": getattr(s, "a2a_enabled", True),
            "mcp": getattr(s, "mcp_enabled", True),
            "benchmark_harness": getattr(s, "enable_benchmark_harness", False),
        },
    })


@router.get("/phase24/benchmark")
async def phase24_benchmark(complexity: str = "L2"):
    """Phase 24: 即时运行 PlanBenchmarkHarness 并返回结果."""
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    if not getattr(s, "enable_benchmark_harness", False):
        return _err("BENCHMARK_DISABLED", "Benchmark harness is disabled via settings.enable_benchmark_harness", status=503)

    from agentportcore.engine.domain.dynamic.services.benchmark_harness import PlanBenchmarkHarness
    harness = PlanBenchmarkHarness()
    result = harness.run(user_query="api_benchmark", complexity_level=complexity)
    import dataclasses
    return JSONResponse(content=dataclasses.asdict(result))
