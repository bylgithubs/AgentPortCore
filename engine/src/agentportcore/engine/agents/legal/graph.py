from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from agentportcore.engine.agents.prompt_registry import LEGAL_PROMPT
from langchain.agents import create_agent
from loguru import logger


class LegalReviewerAgent(BaseAgent):
    name = "法律审查智能体"
    description = "合同审查、合规分析、法律条款解读"
    capabilities = ['legal_review', 'compliance', 'document_analysis']
    context_schema_slug = "LegalReviewerAgentContext"
    default_config = {
        "temperature": 0.3,
        "max_tokens": 4096,
        "tool_approval_mode": "default",
    }
    max_subagent_depth = 0
    is_subagent_capable = True
    supported_plan_levels = ("direct", "sequential")
    can_orchestrate = False
    exposes_as_tool = True

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.application.deps import llm_factory

        ctx = await prepare_runtime_context(context)
        model = llm_factory.create_llm(
            model=ctx["model"],
            temperature=ctx["temperature"],
            max_tokens=ctx["max_tokens"],
        )
        tools = list(ctx.get("tools") or [])
        graph = create_agent(
            model=model,
            tools=tools,
            system_prompt=LEGAL_PROMPT,
            checkpointer=self._get_checkpointer(),
        )
        logger.debug(f"LegalReviewerAgent graph built (tools={len(tools)})")
        return graph

    async def get_default_tools(self, context: dict[str, Any], *, is_subagent: bool = False) -> list[Any]:
        return []