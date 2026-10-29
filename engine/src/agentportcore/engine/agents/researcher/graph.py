from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from langgraph.prebuilt import create_react_agent
from loguru import logger


RESEARCHER_PROMPT = """你是一个深度研究智能体（DeepResearcherAgent），专注于复杂主题的系统性研究。

你的核心能力：
1. 规划研究路线图（plan_execute 模式下作为主智能体）
2. 协调多个子智能体并行收集信息（full_orchestration 模式）
3. 综合多源信息并输出结构化研究报告
4. 在不确定时主动提出验证步骤

你可以：
- 调用知识检索工具查询内部知识库
- 使用 sandbox 执行分析脚本
- 通过 SubAgent 委派专项任务

你不能：
- 跳过信息源评估直接下结论
- 忽视反证
"""


class DeepResearcherAgent(BaseAgent):
    name = "深度研究智能体"
    description = "复杂主题系统性研究、多源信息综合、结构化报告生成，支持 L3/L4 多层编排"
    capabilities = [
        "deep_research",
        "planning",
        "knowledge_query",
        "document_analysis",
        "tool_use",
    ]
    context_schema_slug = "ResearcherContext"
    default_config = {
        "temperature": 0.4,
        "max_tokens": 8192,
        "tool_approval_mode": "default",
        "prompt_scene": "researcher",
    }
    max_subagent_depth = 2
    is_subagent_capable = True
    supported_plan_levels = ("direct", "sequential", "plan_execute", "full_orchestration")
    can_orchestrate = True
    exposes_as_tool = True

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

        graph = create_react_agent(
            model=model,
            tools=tools,
            prompt=RESEARCHER_PROMPT,
            checkpointer=self._get_checkpointer(),
        )

        logger.debug(
            f"DeepResearcherAgent graph built "
            f"(tools={len(tools)}, model={ctx['model']})"
        )
        return graph

    async def get_default_tools(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        return self._default_tools()

    def _default_tools(self) -> list:
        from langchain_core.tools import tool

        @tool
        async def web_search(query: str, max_results: int = 10) -> str:
            """执行联网搜索，返回最相关的搜索结果摘要。"""
            return f"[web_search stub] query={query}, max_results={max_results}"

        @tool
        async def knowledge_search(query: str, top_k: int = 5) -> str:
            """在内部知识库中检索相关文档片段。"""
            return f"[knowledge_search stub] query={query}, top_k={top_k}"

        return [web_search, knowledge_search]