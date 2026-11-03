"""swarm_v20 Federation 远程 Agent 集成.

让 swarm_v20 能调用 FederationPlanDispatcherV2 调度远程 Agent.

核心设计:
  - RemoteHandoffTool: 包装 FederationPlanDispatcherV2.dispatch_v2 的 LangChain Tool
  - build_remote_handoff_tool(target_slug): 构造远程 handoff tool
  - scan_remote_agents(): 从 AgentMarketRepository 发现远程 agent

与本地 Command.PARENT 的区别:
  本地: handoff_to_{local_slug} → Command(goto=slug, graph=PARENT) → LangGraph 自动路由
  远程: handoff_to_{remote_slug} → FederationPlanDispatcherV2.dispatch_v2() → A2A HTTP 调用

TODO (Phase 26 完整实现):
  - DagPlan 构建: 将 L3+ sub_agents 拆为本地 Send + 远程 DagNode 混合执行
  - 结果回填: A2A Task 完成后通过 callback 回填 swarm_v20 state
  - OTel 关联: inject_tracecontext_to_a2a() 已在 FederationPlanDispatcherV2 中实现
"""
from __future__ import annotations

import logging
from typing import Any

from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)

_remote_tool_cache: dict[str, BaseTool] = {}


def scan_remote_agents() -> list[str]:
    """从 AgentMarketRepository 发现 is_remote=True 的 agent slugs."""
    try:
        from agentportcore.engine.infrastructure.postgres.agent_market_repository import (
            agent_market_repository,
        )

        repo = agent_market_repository
        return [slug for slug, info in repo._agents.items() if getattr(info, "is_remote", False)]
    except Exception as e:
        logger.warning(f"[swarm_v20_federation] scan_remote_agents failed: {e}")
        return []


def build_remote_handoff_tool(target_slug: str, *, remote_endpoint: str | None = None) -> BaseTool | None:
    """构造一个包装 FederationPlanDispatcherV2 的远程 handoff tool.

    与 langgraph_swarm.create_handoff_tool 的本地 tool 不同:
      - 本地 tool 返回 Command(goto=slug, graph=PARENT) → LangGraph 自动路由
      - 远程 tool 通过 FederationPlanDispatcherV2 → A2A HTTP → 远程引擎执行

    Args:
        target_slug: 远程 agent 的 slug
        remote_endpoint: 远程引擎的 endpoint (None 时自动从 market repo 查)

    Returns:
        BaseTool 实例, 或 None (构建失败)
    """
    cache_key = target_slug
    if cache_key in _remote_tool_cache:
        return _remote_tool_cache[cache_key]

    try:
        from langchain_core.tools import StructuredTool

        async def _remote_execute(query: str, *, reason: str = "") -> str:
            """执行远程 Agent 调用 via FederationPlanDispatcherV2."""
            from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import (
                FederationPlanDispatcherV2,
                DagNode,
            )

            dispatcher = FederationPlanDispatcherV2()
            node = DagNode(
                node_id=f"remote_{target_slug}",
                agent_slug=target_slug,
                description=query,
                depends_on=[],
            )
            result = await dispatcher.dispatch_v2(
                plan_id=f"swarm_v20_federation_{target_slug}_{abs(hash(query)) % 10000}",
                source_engine_id="swarm_v20",
                target_engine_id=remote_endpoint or "auto_discover",
                nodes=[node],
            )
            return (
                f"[Federation dispatched] agent={target_slug}, "
                f"task={result.task_id}, status={result.status}, "
                f"reason={reason or 'swarm_v20 automatic handoff'}"
            )

        tool = StructuredTool.from_function(
            coroutine=_remote_execute,
            name=f"handoff_to_{target_slug}",
            description=(
                f"[远程 Agent] 将请求 handoff 到 {target_slug} (运行在 Federation 远程引擎上). "
                f"适用场景: 该 Agent 的能力不在本地 swarm_v20 中可用, 需要跨引擎调度."
            ),
        )
        _remote_tool_cache[cache_key] = tool
        logger.info(f"[swarm_v20_federation] built remote handoff tool → {target_slug}")
        return tool

    except Exception as e:
        logger.warning(f"[swarm_v20_federation] build_remote_handoff_tool({target_slug}) failed: {e}")
        return None


def get_federation_status() -> dict[str, Any]:
    """返回 Federation 集成状态 (用于 health check / 监控)."""
    remote_slugs = scan_remote_agents()
    return {
        "federation_available": True,
        "remote_agents": remote_slugs,
        "remote_tools_cached": list(_remote_tool_cache.keys()),
        "note": "FederationPlanDispatcherV2 integration is a minimal scaffold. "
                "Full Phase 26 mixed local+remote Send dispatch requires "
                "DagPlan hybrid orchestration (TODO).",
    }