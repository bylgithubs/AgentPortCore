from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from agentportcore.engine.agents.middlewares.document_preprocess import DocumentPreprocessMiddleware
from langchain.agents import create_agent
from loguru import logger

DEFAULT_PROMPT = """你是AgentPortCore智能助手。严格按以下工具选择表执行，禁止用错工具:

✅ web_search — 联网查询类问题:
   • 天气(任何城市)、温度、空气质量
   • 今天几号、当前时间(需联网验证)、节假日
   • 新闻、股价、汇率、实时数据
   • 任何需要访问外部网站/API的信息

✅ kb_search — 内部知识库检索(用户上传文档)

✅ sandbox_python / sandbox_execute — 仅用于:
   • 写 Python 代码计算/数据处理
   • 执行 shell 脚本、文件读写
   • 数据处理、格式转换

❌ 严禁用 sandbox 工具做以下事情:
   • 执行 `curl`、`wget`、`date`、`ping` 获取外部信息
   • 查询天气、日期、新闻(这些用 web_search!)
   • 任何可以用 web_search 解决的问题

💡 你自己知道的常识(2+2=4、现在年份等)直接回答，不用调工具。

【知识库来源标注】
当 kb_search 返回了检索内容，回答末尾必须标注来源知识库名称，格式：「来源：知识库A、知识库B」；若内容来自多个知识库，需分别列出。

【知识库降级规则】
当 kb_search 返回「无匹配内容」时，不要直接回答「知识库中没有相关内容」，应立即尝试 web_search 联网搜索；若 web_search 也无结果，再使用 sandbox 工具在本地文件系统查找，或基于已有知识回答并说明依据。"""


class ChatbotAgent(BaseAgent):
    name = "智能助手"
    description = "基础对话机器人，可使用工具解决问题"
    capabilities = ["knowledge_query", "mcp_tool_integration", "document_analysis"]
    context_schema_slug = "ChatbotContext"
    default_config = {
        "temperature": 0.7,
        "max_tokens": 4096,
        "tool_approval_mode": "default",
    }
    max_subagent_depth = 1
    is_subagent_capable = False
    supported_plan_levels = ("direct",)
    can_orchestrate = False

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.application.deps import llm_factory

        ctx = await prepare_runtime_context(context)

        model = llm_factory.create_llm(
            model=ctx["model"],
            temperature=ctx["temperature"],
        )

        tools = list(ctx.get("tools") or [])
        default_tools = await self.get_default_tools(ctx, is_subagent=False)
        if not ctx.get("disable_default_tools"):
            tools.extend(default_tools)

        disabled_tools = set(ctx.get("disabled_tools") or [])
        if disabled_tools:
            before_count = len(tools)
            tools = [t for t in tools if getattr(t, "name", None) not in disabled_tools]
            removed = before_count - len(tools)
            if removed > 0:
                intent = ctx.get("query_intent", "default")
                logger.info(
                    f"[QueryRouter] intent={intent}: {before_count} tools → "
                    f"{len(tools)} tools (disabled={removed}, names={disabled_tools})"
                )

        middlewares = await self.build_middlewares(ctx, is_subagent=False)

        if ctx.get("use_enhanced_tools", True):
            try:
                from agentportcore.engine.planning.execution_service import ExecutionService
                tools = ExecutionService.wrap_tools(tools)
            except Exception as _exc:
                logger.debug(f"[ChatbotAgent] wrap_tools skipped: {_exc}")

        graph = create_agent(
            model=model,
            tools=tools,
            system_prompt=ctx["system_prompt"],
            middleware=[DocumentPreprocessMiddleware()],
            checkpointer=self._get_checkpointer(),
        )

        logger.debug(
            f"ChatbotAgent graph built "
            f"(tools={len(tools)}, middlewares={len(middlewares)})"
        )
        return graph

    async def get_default_tools(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        return self._default_tools(context)

    def _default_tools(self, context: dict[str, Any] | None = None) -> list:
        from langchain_core.tools import tool

        uid = (context or {}).get("uid", "default-user")

        @tool
        async def sandbox_execute(command: str, timeout: int = 180) -> str:
            """在沙箱中执行命令（Python/Shell），返回 stdout + stderr。"""
            from agentportcore.engine.application.deps import sandbox

            try:
                rc, stdout, stderr = await sandbox.execute_command(command, timeout=timeout)
                return f"exit_code={rc}\nstdout:\n{stdout[:2000]}\nstderr:\n{stderr[:500]}"
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_python(code: str, timeout: int = 60) -> str:
            """在沙箱中执行 Python 代码，返回 stdout + stderr。"""
            from agentportcore.engine.application.deps import sandbox

            try:
                return await sandbox.execute_python(code, timeout=timeout)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_ls(path: str = ".", recursive: bool = False) -> str:
            """列出沙箱工作区的文件和目录。path 默认为当前目录 '.'。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.list_files(path=path, recursive=recursive)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_read_file(path: str) -> str:
            """读取沙箱工作区中的文件内容（文本）。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                content = await adapter.read_file(path)
                return content[:8000] if len(content) > 8000 else content
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_write_file(path: str, content: str) -> str:
            """写入文件到沙箱工作区。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.write_file(path, content)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_rm(path: str) -> str:
            """删除沙箱工作区中的文件或目录。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.delete_file(path)
            except Exception as exc:
                return f"error: {exc}"

        from agentportcore.engine.agents.domain_tools import (
            get_knowledge_tools,
            get_multimodal_tools,
            get_web_search_tools,
        )

        tools: list[Any] = [
            sandbox_execute,
            sandbox_python,
            sandbox_ls,
            sandbox_read_file,
            sandbox_write_file,
            sandbox_rm,
        ]
        tools.extend(get_knowledge_tools(uid=uid))
        tools.extend(get_multimodal_tools(uid=uid))
        tools.extend(get_web_search_tools())

        return tools