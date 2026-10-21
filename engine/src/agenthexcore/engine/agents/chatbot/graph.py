from __future__ import annotations

from typing import Any

from agenthexcore.engine.agents.base import BaseAgent
from langgraph.prebuilt import create_react_agent
from loguru import logger

DEFAULT_PROMPT = """你是一个智能对话助手，名叫AgentHexCore。
你可以使用工具来帮助解决用户的问题。
请根据用户的需求，选择合适的工具并给出准确的回答。"""


class ChatbotAgent(BaseAgent):
    name = "智能助手"
    description = "基础对话机器人，可使用工具解决问题"
    capabilities = ["knowledge_query", "mcp_tool_integration", "document_analysis"]

    async def _build_graph(self, context: dict) -> Any:
        from agenthexcore.engine.application.deps import llm_factory

        model_name = context.get("model") or "deepseek-v4-flash-0731"
        system_prompt = context.get("system_prompt", DEFAULT_PROMPT)
        temperature = context.get("temperature", 0.7)

        model = llm_factory.create_llm(model=model_name, temperature=temperature)

        tools = list(context.get("tools") or [])
        if not context.get("disable_default_tools"):
            tools.extend(self._default_tools())

        graph = create_react_agent(
            model=model,
            tools=tools,
            prompt=system_prompt,
        )

        logger.debug("ChatbotAgent graph built (langgraph-prebuilt v1.1 API)")
        return graph

    def _default_tools(self) -> list:
        from langchain_core.tools import tool

        @tool
        async def sandbox_execute(command: str, timeout: int = 180) -> str:
            """在沙箱中执行命令（Python/Shell），返回 stdout + stderr。"""
            from agenthexcore.engine.application.deps import sandbox

            try:
                rc, stdout, stderr = await sandbox.execute_command(command, timeout=timeout)
                return f"exit_code={rc}\nstdout:\n{stdout[:2000]}\nstderr:\n{stderr[:500]}"
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_python(code: str, timeout: int = 60) -> str:
            """在沙箱中执行 Python 代码，返回 stdout + stderr。"""
            from agenthexcore.engine.application.deps import sandbox

            try:
                return await sandbox.execute_python(code, timeout=timeout)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_ls(path: str = ".", recursive: bool = False) -> str:
            """列出沙箱工作区的文件和目录。path 默认为当前目录 '.'。"""
            from agenthexcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.list_files(path=path, recursive=recursive)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_read_file(path: str) -> str:
            """读取沙箱工作区中的文件内容（文本）。"""
            from agenthexcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                content = await adapter.read_file(path)
                return content[:8000] if len(content) > 8000 else content
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_write_file(path: str, content: str) -> str:
            """写入文件到沙箱工作区。"""
            from agenthexcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.write_file(path, content)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_rm(path: str) -> str:
            """删除沙箱工作区中的文件或目录。"""
            from agenthexcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.delete_file(path)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def kb_search(query: str, kb_id: str = "default", top_k: int = 5) -> str:
            """从 ParadeDB 知识库（pgvector + pg_search 混合检索）检索相关内容。"""
            from agenthexcore.engine.application.deps import knowledge_base

            try:
                results = await knowledge_base.semantic_search(kb_id, query, top_k=top_k)
                return "\n---\n".join(f"[{i + 1}] {r.content[:500]}" for i, r in enumerate(results))
            except Exception as exc:
                return f"kb_search error: {exc}"

        return [
            sandbox_execute,
            sandbox_python,
            sandbox_ls,
            sandbox_read_file,
            sandbox_write_file,
            sandbox_rm,
            kb_search,
        ]
