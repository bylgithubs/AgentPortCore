"""Swarm — LangGraph Command.PARENT 官方 Handoff 多 Agent 编排.

核心特性:
  - StateGraph(SwarmState) + 7 × subgraph node 直嵌
  - 1 条显式边 (START → route), 其余全靠 Command(goto=...) / Command.PARENT 内联
  - langgraph_swarm.create_handoff_tool → Command(goto=target, graph=Command.PARENT)
  - MetaAgentRouterV2 复杂度路由 + Send 并行 + tool_acl 裁剪
  - 所有 Agent 通过 BaseAgent.get_graph() 获取 compiled graph (graph_registry 缓存)
  - checkpoint_cleanup: AsyncPostgresSaver.aprune() 后台定时清理 checkpoint
"""

from agentportcore.engine.agents.state import SwarmState

from .checkpoint_cleanup import start_checkpoint_cleanup
from .route import ALL_AGENT_SLUGS, BLOCK_HANDOFF, route_node
from .swarm import build_swarm_graph, get_agent_instances

__all__ = [
    "ALL_AGENT_SLUGS",
    "BLOCK_HANDOFF",
    "SwarmState",
    "build_swarm_graph",
    "get_agent_instances",
    "route_node",
    "start_checkpoint_cleanup",
]
