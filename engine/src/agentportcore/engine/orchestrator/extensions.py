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
    """

    name = "rbac"

    def __init__(self, rbac_service: Any | None = None) -> None:
        self._service = rbac_service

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
                    allowed = await self._service.check_permission(user_id, resource, action)
                    if not allowed:
                        denied.append(task.get("task_id", ""))
            if denied:
                return {"rbac_denied_tasks": denied, "permission_passed": False}
            return {"permission_passed": True}
        except Exception as exc:
            logger.debug(f"[extension] rbac.on_security error: {exc}")
            return {}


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


__all__ = [
    "RAGExtension",
    "MultimodalExtension",
    "MCPExtension",
    "A2AExtension",
    "FilePipelineExtension",
    "RBACExtension",
]