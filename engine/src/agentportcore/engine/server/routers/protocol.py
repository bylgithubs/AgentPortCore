from __future__ import annotations

import asyncio
from dataclasses import dataclass

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.roles import is_system_role
from agentportcore.engine.infrastructure.postgres.models import AppUser
from agentportcore.engine.infrastructure.postgres.tenant_repository import (
    hash_api_key,
    tenant_repository,
)
from agentportcore.engine.server.deps.auth import get_optional_current_user
from agentportcore.engine.server.routers._shared import _err
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger

router = APIRouter(tags=["protocol"])

# MCP 工具声明的权限 scope (见 mcp_server.py 注册声明)
_MCP_PERM_READONLY: frozenset[str] = frozenset({"kb:read", "multimodal:read"})
_MCP_PERM_STANDARD: frozenset[str] = frozenset(
    {"agent:invoke", "kb:read", "sandbox:execute", "run:create", "multimodal:read", "multimodal:write"}
)


def _derive_mcp_permissions(role: str | None) -> list[str]:
    """按用户全局角色派生 MCP 工具权限集 (替换硬编码 ['*']).

    - 系统角色 (super_admin/ops/support): 全量
    - owner / member: 常规读写
    - viewer / 未知: 只读
    """
    if is_system_role(role or ""):
        return sorted(_MCP_PERM_STANDARD)
    if role in ("owner", "member"):
        return sorted(_MCP_PERM_STANDARD)
    return sorted(_MCP_PERM_READONLY)


def _resolve_mcp_tenant_id() -> str:
    """解析当前请求的租户 ID, 透传给 call_tool 用于纳管工具的 ReBAC 校验."""
    try:
        from agentportcore.engine.server.middleware import get_current_tenant

        tenant = get_current_tenant()
        return getattr(tenant, "tenant_id", "") or "default"
    except Exception:
        return "default"


@dataclass
class McpClientPrincipal:
    """7.8.8 外部 MCP client 经 X-API-Key 认证后的合成主体.

    uid 形如 ``mcp_client:{tenant_id}``, 绑定租户由 TenantContextMiddleware
    从同一 API Key 解析并写入 current_tenant 上下文; role 用于按
    ``_derive_mcp_permissions`` 派生该 client 可调用的内置 MCP 工具作用域.
    纳管第三方工具仍走 ReBAC, 未显式授权时 fail-close 拒绝.
    """

    uid: str
    role: str
    tenant_id: str


McpPrincipal = AppUser | McpClientPrincipal


async def get_mcp_principal(
    request: Request,
    user: AppUser | None = Depends(get_optional_current_user),
) -> McpPrincipal | None:
    """解析 MCP 调用主体: 优先内部用户 JWT (7.8.5), 其次外部 client X-API-Key (7.8.8)."""
    if user is not None:
        return user
    api_key = request.headers.get("X-API-Key")
    if not api_key:
        return None
    try:
        tenant = await tenant_repository.get_by_api_key(hash_api_key(api_key))
    except Exception:
        logger.exception("MCP API Key 认证解析失败")
        return None
    if tenant is None:
        return None
    role = get_settings().mcp_api_key_default_role or "member"
    return McpClientPrincipal(uid=f"mcp_client:{tenant.tenant_id}", role=role, tenant_id=tenant.tenant_id)


async def _mcp_current_user(
    principal: McpPrincipal | None = Depends(get_mcp_principal),
) -> McpPrincipal | None:
    """MCP 端点认证依赖: mcp_server_auth_required=True 时强制认证 (fail-close).

    支持内部用户 JWT (7.8.5) 与外部 client X-API-Key (7.8.8) 两种凭证,
    任一有效即放行; 均无效时拒绝.
    """
    if get_settings().mcp_server_auth_required and principal is None:
        raise HTTPException(
            status_code=401,
            detail="MCP 端点需要有效访问令牌或 API Key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(request: Request, principal: McpPrincipal | None = Depends(_mcp_current_user)):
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

    if principal is not None:
        uid = principal.uid
        permissions = _derive_mcp_permissions(principal.role)
    else:
        uid = "mcp-dev"
        permissions = sorted(_MCP_PERM_STANDARD)
    tenant_id = _resolve_mcp_tenant_id()
    context = {"permissions": permissions, "uid": uid, "tenant_id": tenant_id}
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
