"""Swarm V20 — LangGraph Command.PARENT 官方 Handoff 多 Agent 编排.

核心特性:
  - StateGraph(SwarmState) + 7 × subgraph node 直嵌
  - 1 条显式边 (START → route), 其余全靠 Command(goto=...) / Command.PARENT 内联
  - langgraph_swarm.create_handoff_tool → Command(goto=target, graph=Command.PARENT)
  - MetaAgentRouterV2 复杂度路由 + Send 并行 + tool_acl 裁剪
  - 所有 Agent 通过 BaseAgent.get_graph() 获取 compiled graph (graph_registry 缓存)
  - checkpoint_cleanup: AsyncPostgresSaver.aprune() 后台定时清理 checkpoint
"""

from .route import route_node, ALL_AGENT_SLUGS, BLOCK_HANDOFF
from .swarm import build_swarm_graph, get_agent_instances
from .checkpoint_cleanup import start_checkpoint_cleanup
from agentportcore.engine.agents.state import SwarmState

__all__ = [
    "route_node",
    "build_swarm_graph",
    "get_agent_instances",
    "ALL_AGENT_SLUGS",
    "BLOCK_HANDOFF",
    "start_checkpoint_cleanup",
    "SwarmState",
]