from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from langchain.agents import create_agent
from loguru import logger

SUBAGENT_PROMPT = """你是一个SubAgent（子智能体），由主Agent派生来执行特定子任务。

你的职责：
1. 聚焦执行主Agent分配的单一子任务，不要扩展到其他领域
2. 使用可用工具高效完成目标
3. 执行完毕后返回清晰的结果摘要
4. 如果遇到阻塞，明确报告原因

你不能：
- 安装新技能/工具
- 生成要呈现给最终用户的 artifacts
- 向用户提问（通过 ask_user_question）
- 再次派生子智能体（递归禁止）

在回答前，先用简短的 TODO 列表规划你的执行步骤。"""


class SubAgent(BaseAgent):
    """方案12 SubAgent实现.

    与 ChatbotAgent 共享同一套基础设施（GraphRegistry + middleware 链），
    但通过以下方式裁剪能力边界:
    1. max_subagent_depth = 0 → 硬禁止进一步派生子智能体
    2. build_middlewares(is_subagent=True) → 基类自动挂 ToolFilterMiddleware + 禁用 OTel
    3. 基类 ToolFilterMiddleware 硬过滤黑名单工具(present_artifacts 等 7 类)
    4. 专属 SUBAGENT_PROMPT — 语义约束行为边界
    """

    name = "子智能体"
    description = "由主Agent派生的专用执行单元，聚焦单一子任务"
    capabilities = ["chat", "tools", "knowledge_query", "multimodal"]
    context_schema_slug = "SubAgentContext"
    default_config = {
    "temperature": 0.3,
    "max_tokens": 2048,
    "tool_approval_mode": "default",
    "prompt_scene": "subagent",
}
    max_subagent_depth = 0
    is_subagent_capable = False
    supported_plan_levels = ("direct",)
    can_orchestrate = False
    exposes_as_tool = False

    async def build_middlewares(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        """SubAgent 裁剪 middleware 链 — 禁用 OTel，挂 ToolFilterMiddleware."""
        return await super().build_middlewares(context, is_subagent=True)

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.agents.middlewares.core import _SUBAGENT_DEFAULT_BLACKLIST
        from agentportcore.engine.application.deps import llm_factory

        ctx = await prepare_runtime_context(context, is_subagent=True)

        disabled = set(ctx.get("disabled_tools", [])) | set(_SUBAGENT_DEFAULT_BLACKLIST)

        model = llm_factory.create_llm(
            model=ctx["model"],
            temperature=0.3,
            max_tokens=ctx["max_tokens"],
        )

        tools = list(ctx.get("tools") or [])

        if not ctx.get("skip_default_domain_tools"):
            from agentportcore.engine.agents.domain_tools import inject_domain_tools

            uid = ctx.get("uid") or "default-user"
            tools = inject_domain_tools(tools, uid=uid, skip=disabled)

        middlewares = await self.build_middlewares(ctx, is_subagent=True)

        graph = create_agent(
            model=model,
            tools=tools,
            system_prompt=ctx.get("system_prompt", SUBAGENT_PROMPT),
            checkpointer=self._get_checkpointer(),
        )

        logger.debug(
            f"SubAgent graph built "
            f"(tools={len(tools)}, disabled={len(disabled)}, middlewares={len(middlewares)})"
        )
        return graph
