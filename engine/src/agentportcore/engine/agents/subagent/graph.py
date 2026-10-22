from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent
from langgraph.prebuilt import create_react_agent
from loguru import logger

_SUBAGENT_DISABLED_TOOLS = frozenset(
    {
        "present_artifacts",
        "ask_user_question",
        "install_skill",
        "create_subagent_run",
        "spawn_subagent",
        "delegate",
        "handoff",
    }
)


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
    """方案12 SubAgent实现。

    与 ChatbotAgent 共享同一套基础设施（GraphRegistry + 3核心Middleware），
    但通过 GovernanceMiddleware 禁用敏感工具、使用专属 prompt 约束行为边界，
    确保子智能体无法绕过主 Agent 的安全闸门。
    """

    name = "子智能体"
    description = "由主Agent派生的专用执行单元，聚焦单一子任务"
    capabilities = ["chat", "tools", "knowledge_query", "multimodal"]

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.application.deps import llm_factory

        model_name = context.get("model") or "deepseek-v4-flash-0731"
        system_prompt = context.get("system_prompt", SUBAGENT_PROMPT)
        temperature = context.get("temperature", 0.3)

        disabled = set(context.get("disabled_tools", [])) | _SUBAGENT_DISABLED_TOOLS

        model = llm_factory.create_llm(model=model_name, temperature=temperature)

        tools = list(context.get("tools") or [])

        if not context.get("skip_default_domain_tools"):
            from agentportcore.engine.agents.domain_tools import inject_domain_tools

            uid = context.get("uid") or "default-user"
            tools = inject_domain_tools(tools, uid=uid, skip=disabled)

        graph = create_react_agent(
            model=model,
            tools=tools,
            prompt=system_prompt,
            middleware=_build_default_middlewares(),
        )

        logger.debug(f"SubAgent graph built (langgraph-prebuilt v1.1 API), disabled={len(disabled)} tools")
        return graph

def _build_default_middlewares() -> list:
    from agentportcore.engine.agents.middlewares.image_input import ImageInputCompatibilityMiddleware

    middlewares: list = [ImageInputCompatibilityMiddleware()]
    return middlewares