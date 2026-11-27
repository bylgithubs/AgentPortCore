"""MCP (Model Context Protocol) 服务端实现

2026 MCP 协议已从客户端工具调用扩展到服务端能力暴露，
AgentPortCore 作为平台级产品需要将内部 Agent 和 Tool 都暴露为 MCP Server。

MCP Server 暴露三类能力：
  - tools:   可执行的函数（Agent 也可以作为 tool 暴露）
  - resources: 可读取的数据（知识库、图谱、运行状态）
  - prompts:  预定义的提示模板（Agent 系统提示的 JSON schema）

传输层：
  - Streamable HTTP (2026 RC，支持 round-robin load balancer)
  - SSE Server-Sent Events (传统 MCP 模式)
  - stdio (本地嵌入式模式)

AAIF 治理清单：
  - 工具权限审计（敏感操作拦截）
  - 参数校验（JSON Schema 验证）
  - 租户隔离（注入 tenant_id 到 MCP request context）
  - 速率限制（按租户/按工具维度）
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC
from typing import TYPE_CHECKING, Any

from agentportcore.engine import __version__
from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass
class MCPTool:
    """MCP Tool 定义"""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]
    output_schema: dict[str, Any] | None = None
    permissions: list[str] = field(default_factory=list)
    side_effects: bool = False
    rate_limit_per_minute: int = 60
    supports_progress: bool = False


@dataclass
class MCPResource:
    """MCP Resource 定义"""

    uri: str
    name: str
    description: str
    mime_type: str = "application/json"
    handler: Callable[..., Any] | None = None


@dataclass
class MCPPrompt:
    """MCP Prompt 定义"""

    name: str
    description: str
    template: str
    arguments: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class MCPServerConfig:
    """MCP Server 配置"""

    server_name: str = "AgentPortCore"
    server_version: str = __version__
    transport: str = "streamable_http"
    host: str = "0.0.0.0"
    port: int = 5051
    enabled: bool = True


class MCPServerManager:
    """MCP Server 管理器

    职责：
    1. 注册 tools/resources/prompts（支持动态注册）
    2. 处理 JSON-RPC 请求（initialize, tools/list, tools/call 等）
    3. AAIF 治理：权限校验、参数验证、速率限制
    """

    def __init__(self) -> None:
        self._tools: dict[str, MCPTool] = {}
        self._resources: dict[str, MCPResource] = {}
        self._prompts: dict[str, MCPPrompt] = {}
        self._rate_limiters: dict[str, list[float]] = {}
        self._tasks: dict[str, dict[str, Any]] = {}
        self._progress_tokens: dict[str, str] = {}
        # 第三方/动态工具纳管 (ReBAC, 阶段三 7.3.9):
        # 注册即写 owner tuple, 注销即清理, call_tool 统一走 ReBAC Check.
        # 内置工具 (无 owner_uid) 暂留字符串 permissions 兼容层, 待用户身份
        # 同步 (7.3.10) 落地后迁移内置工具并删除兼容层.
        self._managed_tools: set[str] = set()
        self._tool_ownership: dict[str, dict[str, str]] = {}

    def register_tool(
        self,
        tool: MCPTool,
        *,
        owner_uid: str = "",
        tenant_id: str = "default",
        visibility: str = "owner",
    ) -> None:
        self._tools[tool.name] = tool
        logger.info(f"MCP tool registered: {tool.name}")
        if owner_uid:
            self._managed_tools.add(tool.name)
            self._tool_ownership[tool.name] = {
                "owner_uid": owner_uid,
                "tenant_id": tenant_id,
                "visibility": visibility,
            }
            self._schedule_tool_grant(tool.name, owner_uid, tenant_id, visibility)

    def _schedule_tool_grant(
        self, name: str, owner_uid: str, tenant_id: str, visibility: str
    ) -> None:
        from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

        async def _grant() -> None:
            await self._grant_tool_ownership(name, owner_uid, tenant_id, visibility)

        safe_create_task(_grant(), name=f"mcp_tool_grant:{name}")

    async def _grant_tool_ownership(
        self, name: str, owner_uid: str, tenant_id: str, visibility: str
    ) -> None:
        from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

        adapter = get_permission_adapter()
        try:
            await adapter.grant("tool", name, "user", owner_uid, "owner", tenant_id=tenant_id)
            if visibility == "tenant":
                await adapter.grant("tool", name, "tenant", tenant_id, "member", tenant_id=tenant_id)
        except Exception as exc:
            logger.debug(f"authz grant tool owner failed (best-effort): {name} {exc}")

    def unregister_tool(self, name: str) -> bool:
        if name in self._tools:
            del self._tools[name]
            if name in self._managed_tools:
                self._managed_tools.discard(name)
                ownership = self._tool_ownership.pop(name, {})
                self._schedule_tool_revoke(name, ownership)
            return True
        return False

    def _schedule_tool_revoke(self, name: str, ownership: dict[str, str]) -> None:
        from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

        async def _revoke() -> None:
            await self._revoke_tool_ownership(name, ownership)

        safe_create_task(_revoke(), name=f"mcp_tool_revoke:{name}")

    async def _revoke_tool_ownership(self, name: str, ownership: dict[str, str]) -> None:
        from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

        adapter = get_permission_adapter()
        owner_uid = ownership.get("owner_uid", "")
        tenant_id = ownership.get("tenant_id", "default")
        visibility = ownership.get("visibility", "owner")
        try:
            if owner_uid:
                await adapter.revoke("tool", name, "user", owner_uid)
            if visibility == "tenant":
                await adapter.revoke("tool", name, "tenant", tenant_id)
        except Exception as exc:
            logger.debug(f"authz revoke tool owner failed (best-effort): {name} {exc}")

    def register_resource(self, resource: MCPResource) -> None:
        self._resources[resource.uri] = resource

    def register_prompt(self, prompt: MCPPrompt) -> None:
        self._prompts[prompt.name] = prompt

    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for t in self._tools.values():
            entry: dict[str, Any] = {
                "name": t.name,
                "description": t.description,
                "inputSchema": t.input_schema,
            }
            if t.output_schema:
                entry["outputSchema"] = t.output_schema
            tools.append(entry)
        return tools

    def list_resources(self) -> list[dict[str, Any]]:
        return [
            {
                "uri": r.uri,
                "name": r.name,
                "description": r.description,
                "mimeType": r.mime_type,
            }
            for r in self._resources.values()
        ]

    def list_prompts(self) -> list[dict[str, Any]]:
        return [
            {
                "name": p.name,
                "description": p.description,
                "arguments": p.arguments,
            }
            for p in self._prompts.values()
        ]

    def list_resource_templates(self) -> list[dict[str, Any]]:
        return [
            {
                "uriTemplate": r.uri,
                "name": r.name,
                "description": r.description,
                "mimeType": r.mime_type,
                "variables": [
                    {"name": v, "description": f"Template variable {v}"} for v in _extract_uri_variables(r.uri)
                ],
            }
            for r in self._resources.values()
            if _extract_uri_variables(r.uri)
        ]

    async def complete(self, params: dict[str, Any]) -> dict[str, Any]:
        ref = params.get("ref", {})
        argument_id = ref.get("argumentId", "")
        ref_name = ref.get("name", "")

        suggestions: list[dict[str, Any]] = []
        if ref_name == "agentportcore_search_knowledge" and argument_id == "kb_id":
            try:
                from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

                _adapter = get_knowledge_base_adapter()
                _kbs = await _adapter.list_kbs(uid="default-user")
                suggestions = [{"value": kb.id, "label": kb.name} for kb in _kbs]
            except Exception:
                suggestions = [{"value": "default", "label": "Default"}]
        elif argument_id == "language":
            suggestions = [
                {"value": "python", "label": "Python"},
                {"value": "bash", "label": "Bash"},
                {"value": "javascript", "label": "JavaScript"},
            ]
        elif argument_id == "plan_type":
            suggestions = [
                {"value": "chat", "label": "Simple chat"},
                {"value": "plan_execute", "label": "Plan and execute"},
                {"value": "full_orchestration", "label": "Full multi-agent orchestration"},
            ]
        return {"completion": {"values": suggestions, "total": len(suggestions), "hasMore": False}}

    def list_tasks(self) -> list[dict[str, Any]]:
        return [self._serialize_task(t) for t in self._tasks.values()]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        task = self._tasks.get(task_id)
        return self._serialize_task(task) if task else None

    async def cancel_task(self, task_id: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            return {"content": [{"type": "text", "text": f"Task '{task_id}' not found"}], "isError": True}
        task["status"] = "cancelled"
        task["lastUpdatedAt"] = _utcnow_iso()
        if task.get("run_id"):
            try:
                from agentportcore.engine.application.use_cases import run_service

                await run_service.cancel_run(task["run_id"])
            except Exception as exc:
                logger.warning(f"Failed to cancel run for task {task_id}: {exc}")
        return {"content": [{"type": "text", "text": f"Task {task_id} cancelled"}], "isError": False}

    def update_task(self, task_id: str, status: str, status_message: str | None = None) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            return {"isError": True, "error": {"code": -32602, "message": f"Task '{task_id}' not found"}}
        valid = {"working", "input_required", "completed", "failed", "cancelled"}
        if status not in valid:
            return {"isError": True, "error": {"code": -32602, "message": f"Invalid status: {status}"}}
        task["status"] = status
        if status_message is not None:
            task["statusMessage"] = status_message
        task["lastUpdatedAt"] = _utcnow_iso()
        return self._serialize_task(task)

    def push_task_update(
        self, task_id: str, progress_delta: int = 1, message: str | None = None
    ) -> dict[str, Any] | None:
        task = self._tasks.get(task_id)
        if task is None:
            return None
        history: list[dict[str, Any]] = task.setdefault("progressHistory", [])
        current = task.get("progress", 0) + progress_delta
        task["progress"] = current
        entry = {
            "progress": current,
            "timestamp": _utcnow_iso(),
        }
        if message:
            entry["message"] = message
        history.append(entry)
        task["lastUpdatedAt"] = _utcnow_iso()
        return entry

    def register_task(
        self,
        task_id: str,
        info: dict[str, Any] | None = None,
        *,
        ttl: int | None = 3600,
        poll_interval: int | None = 5,
    ) -> dict[str, Any]:
        import uuid

        progress_token = f"tok-{uuid.uuid4().hex[:12]}"
        self._progress_tokens[progress_token] = task_id
        now = _utcnow_iso()
        task = {
            "taskId": task_id,
            "status": "working",
            "statusMessage": None,
            "createdAt": now,
            "lastUpdatedAt": now,
            "ttl": ttl,
            "pollInterval": poll_interval,
            "progressToken": progress_token,
            "progress": 0,
            "progressHistory": [],
            **(info or {}),
        }
        self._tasks[task_id] = task
        serialized = self._serialize_task(task)
        serialized["progressToken"] = progress_token
        return serialized

    def handle_progress_notification(self, params: dict[str, Any]) -> None:
        token = params.get("progressToken")
        if not token:
            return
        task_id = self._progress_tokens.get(str(token))
        if not task_id:
            logger.debug(f"Progress notification for unknown token: {token}")
            return
        progress = params.get("progress", 0.0)
        total = params.get("total")
        message = params.get("message")
        task = self._tasks.get(task_id)
        if task is None:
            return
        history: list[dict[str, Any]] = task.setdefault("progressHistory", [])
        entry: dict[str, Any] = {
            "progress": progress,
            "timestamp": _utcnow_iso(),
        }
        if total is not None:
            entry["total"] = total
        if message:
            entry["message"] = message
        history.append(entry)
        task["lastUpdatedAt"] = _utcnow_iso()
        if total is not None and isinstance(progress, (int, float)) and total > 0:
            pct = min(100.0, (float(progress) / float(total)) * 100.0)
            task["progress"] = round(pct, 2)
            if pct >= 100.0 and task["status"] == "working":
                self.update_task(task_id, "completed", message or "Task completed via progress notification")

    def _serialize_task(self, task: dict[str, Any]) -> dict[str, Any]:
        return {
            "taskId": task["taskId"],
            "status": task["status"],
            "statusMessage": task.get("statusMessage"),
            "createdAt": task["createdAt"],
            "lastUpdatedAt": task["lastUpdatedAt"],
            "ttl": task.get("ttl"),
            "pollInterval": task.get("pollInterval"),
            **{
                k: v
                for k, v in task.items()
                if k not in {"taskId", "status", "statusMessage", "createdAt", "lastUpdatedAt", "ttl", "pollInterval"}
            },
        }

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tool = self._tools.get(name)
        if tool is None:
            return {"content": [{"type": "text", "text": f"Tool '{name}' not found"}], "isError": True}

        if not self._check_rate_limit(name, tool.rate_limit_per_minute):
            return {"content": [{"type": "text", "text": "Rate limit exceeded"}], "isError": True}

        ctx = context or {}
        if name in self._managed_tools:
            caller_uid = ctx.get("uid", "")
            caller_tenant = ctx.get("tenant_id", "")
            if not await self._check_tool_invoke_authorized(name, caller_uid, caller_tenant):
                return {
                    "content": [{"type": "text", "text": "Permission denied: not authorized to invoke tool"}],
                    "isError": True,
                }
        elif tool.permissions and context:
            ctx_perms = ctx.get("permissions", [])
            if not any(p in ctx_perms for p in tool.permissions):
                return {
                    "content": [{"type": "text", "text": f"Permission denied: need {tool.permissions}"}],
                    "isError": True,
                }

        try:
            import jsonschema

            if tool.input_schema:
                jsonschema.validate(instance=arguments, schema=tool.input_schema)
        except Exception as exc:
            logger.warning(f"MCP tool '{name}' input validation error: {exc}")
            return {
                "content": [{"type": "text", "text": f"Input validation error: {exc}"}],
                "isError": True,
            }

        try:
            handler_kwargs = dict(arguments)
            if context:
                handler_kwargs["context"] = context

            active_task: dict[str, Any] | None = None
            active_progress_token: str | None = None
            active_task_id: str | None = None

            if tool.supports_progress:
                import uuid

                active_task_id = f"task-{uuid.uuid4().hex[:12]}"
                task_info = self.register_task(
                    active_task_id,
                    info={"tool_name": name, "arguments": arguments},
                )
                active_progress_token = task_info["progressToken"]
                active_task = self._tasks.get(active_task_id)

                def __progress__(
                    progress: float,
                    total: float | None = None,
                    message: str | None = None,
                ) -> None:
                    if active_task_id is None or active_progress_token is None:
                        return
                    self.handle_progress_notification(
                        {
                            "progressToken": active_progress_token,
                            "progress": progress,
                            "total": total,
                            "message": message,
                        }
                    )

                handler_kwargs["__progress__"] = __progress__
                handler_kwargs["progress_token"] = active_progress_token
                handler_kwargs["task_id"] = active_task_id

            raw_result = tool.handler(**handler_kwargs)
            if asyncio.iscoroutine(raw_result):
                raw_result = await raw_result

            if active_task_id is not None and active_task is not None:
                self.update_task(active_task_id, "completed", "Tool execution finished")

            structured_content: dict[str, Any] | None = None
            if isinstance(raw_result, dict):
                structured_content = raw_result
                if tool.output_schema:
                    try:
                        import jsonschema as _js

                        _js.validate(instance=structured_content, schema=tool.output_schema)
                    except Exception as exc:
                        logger.error(f"MCP tool '{name}' output validation error: {exc}")
                        if active_task_id and active_task:
                            self.update_task(active_task_id, "failed", f"Output validation error: {exc}")
                        ov_err_resp: dict[str, Any] = {
                            "content": [{"type": "text", "text": f"Output validation error: {exc}"}],
                            "isError": True,
                        }
                        if active_progress_token is not None:
                            ov_err_resp["progressToken"] = active_progress_token
                            ov_err_resp["taskId"] = active_task_id
                        return ov_err_resp
            from agentportcore.engine.domain.entities.tool_result import coerce_to_llm_text
            text_result = coerce_to_llm_text(raw_result) if raw_result is not None else ""

            resp: dict[str, Any] = {
                "content": [{"type": "text", "text": text_result}],
                "isError": False,
            }
            if structured_content is not None:
                resp["structuredContent"] = structured_content
            if active_progress_token is not None:
                resp["progressToken"] = active_progress_token
                resp["taskId"] = active_task_id
            return resp
        except Exception as exc:
            logger.error(f"MCP tool '{name}' execution error: {exc}", exc_info=True)
            if active_task_id is not None:
                self.update_task(active_task_id, "failed", f"Tool error: {str(exc)[:200]}")
            err_resp: dict[str, Any] = {
                "content": [{"type": "text", "text": f"Error: {str(exc)[:500]}"}],
                "isError": True,
            }
            if active_progress_token is not None:
                err_resp["progressToken"] = active_progress_token
                err_resp["taskId"] = active_task_id
            return err_resp

    def _check_rate_limit(self, name: str, limit_per_minute: int) -> bool:
        import time

        now = time.time()
        window = self._rate_limiters.setdefault(name, [])
        window[:] = [t for t in window if now - t < 60]
        if len(window) >= limit_per_minute:
            return False
        window.append(now)
        return True

    async def _check_tool_invoke_authorized(
        self, name: str, caller_uid: str, caller_tenant: str
    ) -> bool:
        """纳管工具统一 ReBAC Check (tool#invoke), fail-close.

        无调用方身份或授权适配器异常均视为拒绝, 防止基础设施故障时
        动态工具被越权调用.
        """
        if not caller_uid:
            return False
        from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

        adapter = get_permission_adapter()
        try:
            return await adapter.authorize(
                "tool", name, caller_uid, action="invoke", tenant_id=caller_tenant
            )
        except Exception as exc:
            logger.debug(f"authz check tool invoke failed (fail-close): {name} {exc}")
            return False

    async def read_resource(self, uri: str) -> dict[str, Any]:
        resource = self._resources.get(uri)
        if resource is None:
            return {"contents": [], "isError": True}
        if resource.handler is None:
            return {"contents": [], "isError": True}
        try:
            result = resource.handler()
            if asyncio.iscoroutine(result):
                result = await result
            return {"contents": [{"uri": uri, "mimeType": resource.mime_type, "text": json.dumps(result, default=str)}]}
        except Exception:
            return {"contents": [], "isError": True}

    def get_prompt(self, name: str) -> dict[str, Any] | None:
        prompt = self._prompts.get(name)
        if prompt is None:
            return None
        return {"name": prompt.name, "description": prompt.description, "template": prompt.template}

    def build_agent_tools(self) -> None:
        """将 AgentPortCore 内置 Agent 和核心能力注册为 MCP Tools"""
        from agentportcore.engine.agents.registry import agent_registry

        for info in agent_registry.get_all():
            agent_id = info.get("id", "")
            agent_name = info.get("name", agent_id)
            agent_desc = info.get("description", "")
            self.register_tool(
                MCPTool(
                    name=f"agentportcore_{agent_id}",
                    description=f"调用 {agent_name} Agent: {agent_desc}",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "message": {"type": "string", "description": "发送给Agent的消息"},
                            "thread_id": {"type": "string", "description": "会话ID（可选）"},
                            "context": {"type": "object", "description": "额外上下文（可选）"},
                        },
                        "required": ["message"],
                    },
                    handler=lambda agent_id=agent_id, **kwargs: _invoke_agent_via_mcp(agent_id, **kwargs),
                    permissions=["agent:invoke"],
                    rate_limit_per_minute=120,
                )
            )

        self.register_tool(
            MCPTool(
                name="agentportcore_search_knowledge",
                description="在知识库中进行混合检索（向量相似度+图谱邻域+RRF融合）",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "查询内容"},
                        "kb_id": {"type": "string", "description": "知识库ID", "default": "default"},
                        "top_k": {"type": "integer", "description": "返回结果数量", "default": 10},
                        "uid": {"type": "string", "description": "用户租户ID"},
                    },
                    "required": ["query"],
                },
                handler=_kb_search_via_mcp,
                permissions=["kb:read"],
            )
        )

        self.register_tool(
            MCPTool(
                name="agentportcore_sandbox_execute",
                description="在沙箱中执行代码命令",
                input_schema={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "要执行的命令"},
                        "timeout": {"type": "integer", "description": "超时秒数", "default": 30},
                        "language": {
                            "type": "string",
                            "description": "语言",
                            "enum": ["python", "bash", "javascript"],
                            "default": "python",
                        },
                    },
                    "required": ["command"],
                },
                handler=_sandbox_execute_via_mcp,
                permissions=["sandbox:execute"],
                side_effects=True,
                rate_limit_per_minute=30,
            )
        )

        self.register_tool(
            MCPTool(
                name="agentportcore_create_run",
                description="创建一个新的Agent运行",
                input_schema={
                    "type": "object",
                    "properties": {
                        "message": {"type": "string"},
                        "agent_slug": {"type": "string"},
                        "uid": {"type": "string"},
                        "thread_id": {"type": "string"},
                        "plan_type": {"type": "string", "enum": ["chat", "plan_execute", "full_orchestration"]},
                    },
                    "required": ["message", "uid"],
                },
                handler=_create_run_via_mcp,
                permissions=["run:create"],
                side_effects=True,
                rate_limit_per_minute=60,
            )
        )

        self.register_resource(
            MCPResource(
                uri="agentportcore://agents",
                name="Agent Registry",
                description="所有注册Agent的能力列表",
                handler=lambda: agent_registry.get_all(),
            )
        )

        self.register_resource(
            MCPResource(
                uri="agentportcore://run/{run_id}",
                name="Run Details",
                description="指定Run的状态、输出、token使用",
            )
        )

        self.register_prompt(
            MCPPrompt(
                name="agentportcore_plan_and_execute",
                description="规划并执行多Agent任务",
                template="""你是 AgentPortCore 的规划器。给定用户请求：{{message}}
请分析复杂度（L1-L4），选择合适的Agent组合，输出 DAG 执行计划。

可用 Agents: {{available_agents}}""",
                arguments=[
                    {"name": "message", "required": True},
                    {"name": "available_agents", "required": False},
                ],
            )
        )

        self._register_multimodal_tools()

        logger.info(
            f"MCP Server initialized: {len(self._tools)} tools, {len(self._resources)} resources, {len(self._prompts)} prompts"
        )

    def _register_multimodal_tools(self) -> None:
        """注册多模态工具：OCR / 视觉分析 / 表格提取 / 图像生成 / 语音转写"""
        try:
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider
        except Exception as exc:
            logger.warning(f"multimodal provider unavailable, skip multimodal MCP tools: {exc}")
            return

        provider = get_multimodal_provider()

        async def _ocr(image_url: str, **kwargs: Any) -> str:
            return await provider.ocr(image_url)

        async def _vision_analyze(image_url: str, prompt: str, **kwargs: Any) -> str:
            return await provider.vision_analyze(image_url, prompt)

        async def _table_extract(image_url: str, **kwargs: Any) -> str:
            return await provider.table_extract(image_url)

        async def _generate_image(prompt: str, size: str = "1024x1024", **kwargs: Any) -> str:
            return await provider.generate_image(prompt, size)

        async def _transcribe(audio_url: str, **kwargs: Any) -> str:
            return await provider.transcribe(audio_url)

        self.register_tool(
            MCPTool(
                name="agentportcore_multimodal_ocr",
                description="对图片进行 OCR 文字识别，返回识别出的文本",
                input_schema={
                    "type": "object",
                    "properties": {
                        "image_url": {"type": "string", "description": "图片 URL（HTTP/HTTPS 或 minio://）"},
                    },
                    "required": ["image_url"],
                },
                handler=_ocr,
                permissions=["multimodal:read"],
                rate_limit_per_minute=30,
            )
        )

        self.register_tool(
            MCPTool(
                name="agentportcore_multimodal_vision_analyze",
                description="使用视觉 LLM 分析图片，根据 prompt 返回分析结果",
                input_schema={
                    "type": "object",
                    "properties": {
                        "image_url": {"type": "string", "description": "图片 URL（HTTP/HTTPS 或 minio://）"},
                        "prompt": {"type": "string", "description": "分析指令，例如 '描述这张图片'"},
                    },
                    "required": ["image_url", "prompt"],
                },
                handler=_vision_analyze,
                permissions=["multimodal:read"],
                rate_limit_per_minute=20,
            )
        )

        self.register_tool(
            MCPTool(
                name="agentportcore_multimodal_table_extract",
                description="从图片中提取表格，返回 Markdown 格式的表格内容",
                input_schema={
                    "type": "object",
                    "properties": {
                        "image_url": {"type": "string", "description": "包含表格的图片 URL"},
                    },
                    "required": ["image_url"],
                },
                handler=_table_extract,
                permissions=["multimodal:read"],
                rate_limit_per_minute=20,
            )
        )

        self.register_tool(
            MCPTool(
                name="agentportcore_multimodal_generate_image",
                description="根据文本 prompt 生成图片，返回生成图片的 URL",
                input_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "图片描述文本"},
                        "size": {"type": "string", "description": "图片尺寸，如 1024x1024", "default": "1024x1024"},
                    },
                    "required": ["prompt"],
                },
                handler=_generate_image,
                permissions=["multimodal:write"],
                side_effects=True,
                rate_limit_per_minute=10,
            )
        )

        self.register_tool(
            MCPTool(
                name="agentportcore_multimodal_transcribe",
                description="对音频文件进行语音转写，返回识别出的文本",
                input_schema={
                    "type": "object",
                    "properties": {
                        "audio_url": {"type": "string", "description": "音频文件 URL（HTTP/HTTPS 或 minio://）"},
                    },
                    "required": ["audio_url"],
                },
                handler=_transcribe,
                permissions=["multimodal:read"],
                rate_limit_per_minute=20,
            )
        )

        logger.info("MCP multimodal tools registered: ocr, vision_analyze, table_extract, generate_image, transcribe")


async def _invoke_agent_via_mcp(agent_id: str, message: str, thread_id: str | None = None, **kwargs: Any) -> str:
    from agentportcore.engine.application.use_cases import run_service

    ctx = kwargs.pop("context", {})
    uid = ctx.get("uid", "mcp-user")

    result = await run_service.create_chat_run(
        uid=uid,
        agent_slug=agent_id,
        message=message,
        thread_id=thread_id,
        agent_context=ctx,
    )
    return f"Run created: run_id={result.run_id}"


async def _kb_search_via_mcp(
    query: str, kb_id: str | None = None, kb_ids: list[str] | str | None = None, top_k: int = 10, **kwargs: Any
) -> str:
    ctx = kwargs.pop("context", {})
    uid = kwargs.get("uid") or ctx.get("uid", "anonymous")
    try:
        resolved_kb_ids: list[str] = []
        if kb_ids:
            if isinstance(kb_ids, str):
                resolved_kb_ids = [x.strip() for x in kb_ids.split(",") if x.strip()]
            else:
                resolved_kb_ids = list(kb_ids)
        if kb_id and kb_id not in resolved_kb_ids:
            resolved_kb_ids.insert(0, kb_id)
        if not resolved_kb_ids:
            resolved_kb_ids = ["default"]

        from agentportcore.engine.infrastructure.knowledge.retrieval.engine import hybrid_search

        results = await hybrid_search(
            kb_ids=resolved_kb_ids,
            query=query,
            uid=uid,
            top_k=top_k,
            strategy="hybrid",
        )
        return json.dumps(
            [{"chunk_id": r.chunk_id, "content": r.content, "score": r.final_score or 0.0} for r in results],
            ensure_ascii=False,
            default=str,
        )
    except Exception as exc:
        return f"Search failed: {exc}"


async def _sandbox_execute_via_mcp(command: str, timeout: int = 30, language: str = "python", **kwargs: Any) -> str:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    ctx = kwargs.pop("context", {})
    uid = ctx.get("uid", "mcp-user")
    thread_id = kwargs.get("thread_id") or ctx.get("thread_id", "mcp-thread")
    try:
        session = await sandbox_manager.acquire(uid, thread_id)
        cmd = f"python3 -c {command!r}" if language == "python" else command
        rc, stdout, stderr = await sandbox_manager.execute_checked(
            session.session_id, cmd, timeout=timeout, caller_uid=uid
        )
        return f"exit_code={rc}\nstdout:\n{stdout}\nstderr:\n{stderr}"
    except Exception as exc:
        return f"Execution failed: {exc}"


async def _create_run_via_mcp(message: str, uid: str, agent_slug: str | None = None, **kwargs: Any) -> str:
    from agentportcore.engine.application.use_cases import run_service

    thread_id = kwargs.get("thread_id")
    plan_type = kwargs.get("plan_type")

    result = await run_service.create_chat_run(
        uid=uid,
        agent_slug=agent_slug or "ChatbotAgent",
        message=message,
        thread_id=thread_id,
        plan_type=plan_type,
    )
    return json.dumps({"run_id": result.run_id, "thread_id": result.thread_id}, ensure_ascii=False)


async def handle_mcp_jsonrpc(request: dict[str, Any], *, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """处理 MCP JSON-RPC 请求（Streamable HTTP 传输层入口）

    MCP 2026-07-28 规范要求：
      - protocolVersion: "2026-07-28"
      - 无状态核心（天然符合，本实现每次独立处理）
      - 每个请求可携带 _meta（用于 trace context / progress token 等）
      - 响应中附加 server _meta（latency_ms / _server 等）
    """
    import time as _time

    method = request.get("method")
    req_id = request.get("id")
    params = request.get("params", {})
    req_meta = params.pop("_meta", {}) if isinstance(params, dict) else {}

    effective_context = dict(context or {})
    effective_context["_request_meta"] = req_meta

    _t0 = _time.perf_counter()

    if method and method.startswith("notifications/"):
        if method == "notifications/progress":
            mcp_server_manager.handle_progress_notification(params)
        elif method == "notifications/message":
            logger.debug(f"MCP notification/message: {params}")
        return None

    if method == "initialize":
        result = {
            "protocolVersion": "2026-07-28",
            "serverInfo": {"name": "AgentPortCore", "version": __version__},
            "capabilities": {
                "tools": {"listChanged": True},
                "resources": {"subscribe": True, "listChanged": True},
                "prompts": {"listChanged": True},
                "completions": {},
                "tasks": {"list": {}, "update": {}, "cancel": {}},
            },
        }

    elif method == "tools/list":
        result = {"tools": mcp_server_manager.list_tools()}

    elif method == "tools/call":
        name = params.get("name", "")
        arguments = params.get("arguments", {})
        result = await mcp_server_manager.call_tool(name, arguments, context=effective_context)

    elif method == "resources/list":
        result = {"resources": mcp_server_manager.list_resources()}

    elif method == "resources/read":
        uri = params.get("uri", "")
        result = await mcp_server_manager.read_resource(uri)

    elif method == "resources/templates/list":
        result = {"resourceTemplates": mcp_server_manager.list_resource_templates()}

    elif method == "prompts/list":
        result = {"prompts": mcp_server_manager.list_prompts()}

    elif method == "prompts/get":
        name = params.get("name", "")
        prompt = mcp_server_manager.get_prompt(name)
        result = prompt or {"isError": True}

    elif method == "completion/complete":
        result = await mcp_server_manager.complete(params)

    elif method == "tasks/list":
        result = {"tasks": mcp_server_manager.list_tasks()}

    elif method == "tasks/get":
        task_id = params.get("taskId", "")
        result = mcp_server_manager.get_task(task_id) or {"isError": True}

    elif method == "tasks/cancel":
        task_id = params.get("taskId", "")
        result = await mcp_server_manager.cancel_task(task_id, effective_context)

    elif method == "tasks/update":
        task_id = params.get("taskId", "")
        status = params.get("status", "")
        status_message = params.get("statusMessage")
        result = mcp_server_manager.update_task(task_id, status, status_message)

    elif method == "ping":
        result = {}

    else:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    _latency_ms = round((_time.perf_counter() - _t0) * 1000, 3)
    if isinstance(result, dict) and "_meta" not in result:
        result["_meta"] = {"_server": "AgentPortCore", "protocolVersion": "2026-07-28", "latencyMs": _latency_ms}

    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _utcnow_iso() -> str:
    from datetime import datetime

    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_uri_variables(uri: str) -> list[str]:
    import re

    return re.findall(r"\{(\w+)\}", uri)


mcp_server_manager = MCPServerManager()
