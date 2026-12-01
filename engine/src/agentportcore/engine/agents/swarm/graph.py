"""SwarmAgent — BaseAgent wrapper 桥接 build_swarm_graph → agent_registry.

当 settings.swarm_mode == "on" 时, core.py 自动将 agent_slug 路由到此 agent,
底层返回 build_swarm_graph() 编译后的多智能体编排引擎.
"""


from typing import Any

from loguru import logger

from agentportcore.engine.agents.base import BaseAgent


class SwarmAgent(BaseAgent):
    id = "SwarmAgent"
    name = "SwarmAgent"
    description = "Swarm 多智能体编排引擎 (复杂度感知路由 + 并行 Send + 深度编排)"
    capabilities = ["multi_agent_orchestration", "dynamic_routing", "parallel_execution", "deep_orchestration"]

    async def _build_graph(self, context: dict[str, Any]) -> Any:
        from agentportcore.engine.agents.swarm.swarm import build_swarm_graph

        logger.info("[SwarmAgent] delegating to build_swarm_graph()")
        return await build_swarm_graph(parent_context=context)