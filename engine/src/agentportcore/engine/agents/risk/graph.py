from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from langchain.agents import create_agent
from loguru import logger

RISK_PROMPT = """你是一个风险评估智能体，专注于项目风险识别、量化评估、缓解策略建议。

你的原则：
1. 以事实和证据为基础，不做无根据推断
2. 识别信息缺口，明确标注不确定性
3. 输出结构化结论：发现 → 分析 → 建议
"""


class RiskAssessorAgent(BaseAgent):
    name = "风险评估智能体"
    description = "项目风险识别、量化评估、缓解策略建议"
    capabilities = ['risk_assessment', 'quantitative_analysis', 'report_generation']
    context_schema_slug = "RiskAssessorAgentContext"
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
            system_prompt=RISK_PROMPT,
            checkpointer=self._get_checkpointer(),
        )
        logger.debug(f"RiskAssessorAgent graph built (tools={len(tools)})")
        return graph

    async def get_default_tools(self, context: dict[str, Any], *, is_subagent: bool = False) -> list[Any]:
        return []
