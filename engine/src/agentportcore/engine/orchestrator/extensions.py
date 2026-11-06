"""扩展点具体实现 — RAG / 多模态 / MCP / A2A / 文件管道 / RBAC.

每个扩展实现 ExtensionPoint 协议, 通过 extension_registry 注册后,
在主流程关键节点 (on_analyze / on_plan / on_execute / on_security) 被调用.

设计原则:
  - 依赖基础设施抽象接口 (KnowledgeStore / MCPClient / A2AClient / FilePipeline / RBACService),
    基础设施缺失时优雅降级 (no-op), 不阻断主流程.
  - 所有扩展在 on_* 方法中捕获异常并降级, 保证主流程不被扩展故障拖垮.
"""
from __future__ import annotations

import json
from typing import Any

from loguru import logger

from agentportcore.engine.orchestrator.extension_point import ExtensionPoint


class RAGExtension(ExtensionPoint):
    """RAG 扩展 — Analyze 节点后注入检索增强上下文.

    依赖 KnowledgeStore 抽象 (pgvector / elasticsearch / 外部向量库).
    检索到的上下文注入 state 的 implicit_constraints / messages.
    """

    name = "rag"

    def __init__(self, knowledge_store: Any | None = None, top_k: int = 5) -> None:
        self._store = knowledge_store
        self._top_k = top_k

    async def on_analyze(self, state: dict[str, Any]) -> dict[str, Any]:
        if not self._store:
            return {}
        try:
            query = state.get("query", "")
            if not query:
                return {}
            docs = await self._store.search(query, top_k=self._top_k)
            if not docs:
                return {}
            context = "\n".join(
                f"[参考文档{i+1}]: {getattr(d, 'content', str(d))}"
                for i, d in enumerate(docs)
            )
            return {
                "implicit_constraints": [f"RAG上下文:\n{context}"],
            }
        except Exception as exc:
            logger.debug(f"[extension] rag.on_analyze error: {exc}")
            return {}


class MultimodalExtension(ExtensionPoint):
    """多模态扩展 — 处理图片/音频/视频输入, 转换为文本描述.

    依赖 MultimodalService 抽象 (图像理解 / 语音转文字 / 视频摘要).
    Analyze 节点后将多模态内容转为文本约束注入 state.
    """

    name = "multimodal"

    def __init__(self, multimodal_service: Any | None = None) -> None:
        self._service = multimodal_service

    async def on_analyze(self, state: dict[str, Any]) -> dict[str, Any]:
        if not self._service:
            return {}
        try:
            media = state.get("media_inputs", [])
            if not media:
                return {}
            descriptions: list[str] = []
            for item in media:
                try:
                    desc = await self._service.describe(item)
                    if desc:
                        descriptions.append(f"[多模态输入]: {desc}")
                except Exception as exc:
                    logger.debug(f"[extension] multimodal describe error: {exc}")
            return {"implicit_constraints": descriptions} if descriptions else {}
        except Exception as exc:
            logger.debug(f"[extension] multimodal.on_analyze error: {exc}")
            return {}


class MCPExtension(ExtensionPoint):
    """MCP (Model Context Protocol) 扩展 — 任务执行后接入 MCP 工具结果.

    依赖 MCPClient 抽象.
    当任务结果为 MCP tool call 格式时, 通过 MCP client 调用并返回结果.
    """

    name = "mcp"

    def __init__(self, mcp_client: Any | None = None) -> None:
        self._client = mcp_client

    async def on_execute(self, task: dict[str, Any], result: Any) -> Any:
        if not self._client or not isinstance(result, str):
            return result
        try:
            parsed = _try_parse_mcp_call(result)
            if not parsed:
                return result
            tool_name = parsed.get("tool")
            args = parsed.get("arguments", {})
            if not tool_name:
                return result
            mcp_result = await self._client.call_tool(tool_name, args)
            return json.dumps(mcp_result, ensure_ascii=False) if not isinstance(mcp_result, str) else mcp_result
        except Exception as exc:
            logger.debug(f"[extension] mcp.on_execute error: {exc}")
            return result


class A2AExtension(ExtensionPoint):
    """A2A (Agent-to-Agent) 扩展 — Planner 后将子任务派发给外部 Agent.

    依赖 A2AClient 抽象.
    当 plan 中任务的 agent_slug 为外部 Agent ID 时, 通过 A2A 协议调用.
    """

    name = "a2a"

    def __init__(self, a2a_client: Any | None = None) -> None:
        self._client = a2a_client

    async def on_plan(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        if not self._client:
            return {}
        try:
            external_agents = await self._client.list_agents()
            if not external_agents:
                return {}
            external_ids = {a.get("id") for a in external_agents if isinstance(a, dict)}
            tasks = plan.get("tasks", [])
            for task in tasks:
                if isinstance(task, dict) and task.get("agent_slug") in external_ids:
                    task["a2a_remote"] = True
            return {"plan": plan}
        except Exception as exc:
            logger.debug(f"[extension] a2a.on_plan error: {exc}")
            return {}


class FilePipelineExtension(ExtensionPoint):
    """文件管道扩展 — 任务执行后处理文件结果 (存储/转换/索引).

    依赖 FilePipeline 抽象 (S3 / 本地文件 / 文档转换).
    当任务结果包含文件路径或二进制内容时, 进行持久化与索引.
    """

    name = "file_pipeline"

    def __init__(self, file_pipeline: Any | None = None) -> None:
        self._pipeline = file_pipeline

    async def on_execute(self, task: dict[str, Any], result: Any) -> Any:
        if not self._pipeline or not isinstance(result, str):
            return result
        try:
            file_paths = _extract_file_paths(result)
            if not file_paths:
                return result
            processed: list[str] = []
            for path in file_paths:
                try:
                    stored = await self._pipeline.store(path)
                    if stored:
                        processed.append(stored)
                except Exception as exc:
                    logger.debug(f"[extension] file_pipeline store error: {exc}")
            if processed:
                return result + f"\n[文件管道] 已处理: {', '.join(processed)}"
            return result
        except Exception as exc:
            logger.debug(f"[extension] file_pipeline.on_execute error: {exc}")
            return result


class RBACExtension(ExtensionPoint):
    """RBAC 扩展 — SecurityGate 中增加基于角色的访问控制校验.

    依赖 RBACService 抽象.
    校验当前用户对 plan 中任务涉及的资源是否有操作权限.
    支持字段级脱敏 (field_level_masking)：按角色对敏感字段进行脱敏.
    支持权限变更实时生效 (permission_change_realtime)：缓存 TTL 默认 5 秒.
    """

    name = "rbac"

    DEFAULT_MASKED_FIELDS = {
        "email": "mask_email",
        "phone": "mask_phone",
        "id_card": "mask_id_card",
        "password": "mask_all",
        "credit_card": "mask_credit_card",
        "address": "mask_address",
        "salary": "mask_all",
    }

    def __init__(self, rbac_service: Any | None = None) -> None:
        self._service = rbac_service
        self._permission_cache: dict[str, tuple[bool, float]] = {}
        self._cache_ttl_seconds: float = 5.0

    async def on_security(self, plan: dict[str, Any], security_result: dict[str, Any]) -> dict[str, Any]:
        if not self._service:
            return {}
        try:
            user_id = security_result.get("uid") or security_result.get("user_id")
            if not user_id:
                return {}
            tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
            denied: list[str] = []
            for task in tasks:
                if not isinstance(task, dict):
                    continue
                resource = _extract_resource(task.get("description", ""))
                action = _extract_action(task.get("description", ""))
                if resource and action:
                    allowed = await self._check_permission_cached(user_id, resource, action)
                    if not allowed:
                        denied.append(task.get("task_id", ""))
            result: dict[str, Any] = {}
            if denied:
                result["rbac_denied_tasks"] = denied
                result["permission_passed"] = False
            else:
                result["permission_passed"] = True
            return result
        except Exception as exc:
            logger.debug(f"[extension] rbac.on_security error: {exc}")
            return {}

    async def _check_permission_cached(self, user_id: str, resource: str, action: str) -> bool:
        import time
        cache_key = f"{user_id}:{resource}:{action}"
        now = time.time()
        cached = self._permission_cache.get(cache_key)
        if cached and (now - cached[1]) < self._cache_ttl_seconds:
            return cached[0]
        allowed = await self._service.check_permission(user_id, resource, action)
        self._permission_cache[cache_key] = (allowed, now)
        return allowed

    def mask_fields_by_role(self, data: dict[str, Any], role: str) -> dict[str, Any]:
        """按角色对敏感字段进行脱敏.

        角色权限分级:
          - admin: 不脱敏
          - analyst: 脱敏个人身份信息 (email, phone, id_card)
          - viewer: 脱敏所有敏感字段
        """
        if not isinstance(data, dict):
            return data
        if role == "admin":
            return data
        masked = dict(data)
        fields_to_mask = set()
        if role == "analyst":
            fields_to_mask = {"email", "phone", "id_card"}
        else:
            fields_to_mask = set(self.DEFAULT_MASKED_FIELDS.keys())
        for field in fields_to_mask:
            if field in masked:
                mask_fn_name = self.DEFAULT_MASKED_FIELDS.get(field, "mask_all")
                masked[field] = self._apply_mask(masked[field], mask_fn_name)
        return masked

    @staticmethod
    def _apply_mask(value: Any, mask_fn: str) -> Any:
        if value is None:
            return value
        s = str(value)
        if mask_fn == "mask_email":
            if "@" in s:
                name, domain = s.split("@", 1)
                return f"{name[:2]}***@{domain}"
            return "***"
        if mask_fn == "mask_phone":
            if len(s) >= 7:
                return f"{s[:3]}****{s[-4:]}"
            return "****"
        if mask_fn == "mask_id_card":
            if len(s) >= 10:
                return f"{s[:4]}********{s[-4:]}"
            return "********"
        if mask_fn == "mask_credit_card":
            digits = s.replace(" ", "")
            if len(digits) >= 8:
                return f"{digits[:4]} **** **** {digits[-4:]}"
            return "****"
        if mask_fn == "mask_address":
            return s[:6] + "***" if len(s) > 6 else "***"
        return "***"

    def invalidate_permission_cache(self) -> None:
        """权限变更时调用，清空缓存实现实时生效."""
        self._permission_cache.clear()


def _try_parse_mcp_call(text: str) -> dict[str, Any] | None:
    """尝试从字符串中解析 MCP tool call JSON 格式."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    try:
        data = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return None
    if isinstance(data, dict) and ("tool" in data or "name" in data):
        return {"tool": data.get("tool") or data.get("name"), "arguments": data.get("arguments", data.get("args", {}))}
    return None


_FILE_PATH_RE = None


def _extract_file_paths(text: str) -> list[str]:
    """从文本中提取文件路径 (简单启发式)."""
    global _FILE_PATH_RE
    if _FILE_PATH_RE is None:
        import re
        _FILE_PATH_RE = re.compile(r"(?:^|[\s,，])(/[\w./-]+\.[\w]{2,5})")
    return [m.group(1) for m in _FILE_PATH_RE.finditer(text)]


def _extract_resource(description: str) -> str | None:
    """从任务描述中提取资源标识 (表/文件/服务)."""
    import re
    m = re.search(r"(?:table|file|service|bucket|queue)\s+([\w./-]+)", description, re.IGNORECASE)
    return m.group(1) if m else None


def _extract_action(description: str) -> str | None:
    """从任务描述中提取动作 (read/write/delete/...)."""
    import re
    m = re.search(r"\b(read|select|write|update|insert|delete|drop|create|execute|grant|revoke)\b", description, re.IGNORECASE)
    return m.group(1).lower() if m else None


class AgentConfigVisualizationExtension(ExtensionPoint):
    """Agent 配置可视化扩展 — 生成 Agent 拓扑/配置/计划的可视化描述.

    用途:
      - Plan 节点后生成 plan 的节点-边图描述 (DOT/Mermaid 格式)
      - 供前端渲染 Agent 协作拓扑 / 任务依赖 DAG
      - 配置驱动, 不依赖特定前端框架
    """

    name = "agent_config_visualization"

    def __init__(self, output_format: str = "mermaid") -> None:
        self._format = output_format

    async def on_plan(self, state: dict[str, Any]) -> dict[str, Any]:
        plan = state.get("plan") or {}
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        if not tasks:
            return {}
        try:
            viz = self._render(tasks)
            return {"plan_visualization": viz}
        except Exception as exc:
            logger.debug(f"[extension] agent_config_visualization.on_plan error: {exc}")
            return {}

    def _render(self, tasks: list[dict[str, Any]]) -> str:
        if self._format == "dot":
            return self._render_dot(tasks)
        return self._render_mermaid(tasks)

    def _render_mermaid(self, tasks: list[dict[str, Any]]) -> str:
        lines = ["graph TD"]
        for t in tasks:
            tid = t.get("id", "")
            label = str(t.get("description", tid))[:30]
            lines.append(f'    {tid}["{label}"]')
            for dep in t.get("depends_on", []) or []:
                lines.append(f"    {dep} --> {tid}")
        return "\n".join(lines)

    def _render_dot(self, tasks: list[dict[str, Any]]) -> str:
        lines = ["digraph plan {"]
        for t in tasks:
            tid = t.get("id", "")
            label = str(t.get("description", tid))[:30]
            lines.append(f'    {tid} [label="{label}"];')
            for dep in t.get("depends_on", []) or []:
                lines.append(f"    {dep} -> {tid};")
        lines.append("}")
        return "\n".join(lines)


__all__ = [
    "RAGExtension",
    "MultimodalExtension",
    "MCPExtension",
    "A2AExtension",
    "FilePipelineExtension",
    "RBACExtension",
    "AgentConfigVisualizationExtension",
]