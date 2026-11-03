"""DeepAgentBuilder — deepagents.create_deep_agent 封装.

场景 4: L4 超复杂度深度编排 — 内部 planner → search ↔ reflect → synthesis 自循环.
返回 CompiledStateGraph, 作为 swarm_v20 的第 7 个 subgraph node.
"""
from __future__ import annotations

from typing import Any

from deepagents import create_deep_agent


DEFAULT_DEEP_AGENT_PROMPT = (
    "你是 DeepAgent — 一个擅长复杂任务深度研究和自主规划的超级 Agent.\n"
    "你可以:\n"
    "  1. 分解复杂问题为子问题 (planner)\n"
    "  2. 自我反思优化 (reflect)\n"
    "  3. 综合生成高质量输出 (synthesis)\n\n"
    "对于 L4 超复杂度任务, 你是最佳执行者."
)


class DeepAgentBuilder:
    """构建 deep_agent subgraph — 复用项目 LLM 配置.

    Phase 3 (当前): 仅基础 create_deep_agent, 不传 subagents
    Phase 4 (后续): 注入 SubAgent + AsyncSubAgentMiddleware 实现分布式 Agent 调度
    """

    def __init__(
        self,
        system_prompt: str | None = None,
        model: Any = None,
    ) -> None:
        self.system_prompt = system_prompt or DEFAULT_DEEP_AGENT_PROMPT
        self._model = model

    async def build(self) -> Any:
        """构建 deep_agent CompiledStateGraph.

        与 BaseAgent.get_graph() 不同:
          - 底层 deepagents.create_deep_agent 是同步函数, 包一层 async 以匹配 swarm_v20._build_agent_subgraphs 的 asyncio.gather 接口
          - 不需要 context hash 缓存 (每次构建开销极小)
          - 直接返回 CompiledStateGraph
        """
        from agentportcore.engine.application.deps import llm_factory
        from agentportcore.engine.config.settings import get_settings
        from langgraph.checkpoint.memory import MemorySaver

        s = get_settings()
        model = self._model or llm_factory.create_llm(model=s.default_llm_model)

        graph = create_deep_agent(
            model=model,
            system_prompt=self.system_prompt,
            checkpointer=MemorySaver(),
            name="deep_agent",
            debug=False,
        )

        return graph