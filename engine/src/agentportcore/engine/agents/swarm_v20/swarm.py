"""StateGraph 编排核心 — 零 wrapper、零 post_execute、1 条显式边.

所有 Agent 通过 BaseAgent.get_graph(context) 获取 compiled LangGraph,
graph_registry 自动按 (agent_id, context_hash) 缓存.

Phase 1: MemorySaver checkpointer (单线程内存 checkpoint)
Phase 4: 切换 AsyncPostgresSaver (psycopg 驱动, 见 build_swarm_graph 注释)
"""
from __future__ import annotations

import asyncio
from typing import Any

from langgraph.graph import StateGraph, START
from loguru import logger

from agentportcore.engine.agents.state import SwarmState
from agentportcore.engine.agents.swarm_v20.route import ALL_AGENT_SLUGS


async def _resolve_checkpointer(database_url: str | None):
    """resolve best available checkpointer — AsyncPostgresSaver > MemorySaver fallback.

    LangGraph AsyncPostgresSaver 用 psycopg driver, settings.database_url 是 asyncpg,
    所以需要把 postgresql+asyncpg:// 转成 postgresql://.

    手动 psycopg AsyncConnection.connect — 连接保持活跃直到进程退出, 供多 worker 共享 checkpoint.
    """
    from langgraph.checkpoint.memory import MemorySaver

    try:
        from psycopg import AsyncConnection
        from psycopg.rows import dict_row
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        if database_url:
            psycopg_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
            psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")
            conn = await AsyncConnection.connect(
                psycopg_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
            )
            checkpointer = AsyncPostgresSaver(conn=conn)
            logger.info("[swarm_v20] AsyncPostgresSaver connected ✅")
            return checkpointer
    except Exception as exc:
        logger.warning(f"[swarm_v20] AsyncPostgresSaver unavailable, fallback MemorySaver: {exc}")

    return MemorySaver()


def get_agent_instances() -> dict[str, Any]:
    """实例化所有 Agent — 6 × BaseAgent 子类 + 1 × DeepAgentBuilder (deepagents).

    BaseAgent 子类通过 get_graph(context) 获取 compiled graph (graph_registry 缓存);
    DeepAgentBuilder 通过 async build() 直接返回 deepagents.create_deep_agent 的 graph.
    """
    from agentportcore.engine.agents.chatbot.graph import ChatbotAgent
    from agentportcore.engine.agents.legal.graph import LegalReviewerAgent
    from agentportcore.engine.agents.risk.graph import RiskAssessorAgent
    from agentportcore.engine.agents.critic.graph import CriticAgent
    from agentportcore.engine.agents.researcher.graph import DeepResearcherAgent
    from agentportcore.engine.agents.subagent.graph import SubAgent
    from agentportcore.engine.agents.swarm_v20.deep_agent import DeepAgentBuilder

    return {
        "chatbot": ChatbotAgent(),
        "legal_reviewer": LegalReviewerAgent(),
        "risk_assessor": RiskAssessorAgent(),
        "critic": CriticAgent(),
        "deep_researcher": DeepResearcherAgent(),
        "subagent": SubAgent(),
        "deep_agent": DeepAgentBuilder(),
    }


async def _build_agent_subgraphs(
    agents: dict[str, Any],
    parent_context: dict[str, Any],
) -> dict[str, Any]:
    """并行构建所有 Agent 的 compiled LangGraph.

    BaseAgent 子类 → agent.get_graph(ctx) 走 graph_registry 缓存;
    DeepAgentBuilder → async agent.build() 用 deepagents.create_deep_agent 构建.
    """
    parent_context = dict(parent_context) if parent_context else {}

    async def _build_one(slug: str, agent: Any) -> tuple[str, Any]:
        ctx = dict(parent_context)
        ctx.setdefault("handoff_targets", [s for s in ALL_AGENT_SLUGS if s != slug])
        ctx.setdefault("swarm_mode", True)
        ctx.setdefault("tools", [])
        ctx.setdefault("system_prompt", "")

        if slug == "deep_agent":
            compiled = await agent.build()
        else:
            compiled = await agent.get_graph(ctx)
        return slug, compiled

    results = await asyncio.gather(
        *[_build_one(slug, agent) for slug, agent in agents.items()]
    )
    return dict(results)


async def build_swarm_graph(
    *,
    parent_context: dict[str, Any] | None = None,
) -> Any:
    """构建并编译 Swarm V20 StateGraph.

    架构:
      StateGraph(SwarmState)
      ├── node "route" (route_node — MetaAgentRouterV2 复杂度感知)
      ├── node "chatbot" (subgraph 直嵌 — ChatbotAgent compiled graph)
      ├── node "legal_reviewer" (subgraph 直嵌)
      ├── node "risk_assessor" (subgraph 直嵌)
      ├── node "critic" (subgraph 直嵌)
      ├── node "deep_researcher" (subgraph 直嵌)
      ├── node "subagent" (subgraph 直嵌)
      └── START → "route" (唯一显式边)
      其他路由全靠 Command(goto=...) / Command.PARENT 内联.

    Phase 1 (当前): MemorySaver checkpointer — 单线程内存 checkpoint, 适合开发/单 worker
    Phase 4 (后续): 切换 AsyncPostgresSaver — 多 worker 共享 checkpoint + checkpoint_blobs 大对象存储
                    注意: settings.database_url 是 asyncpg 驱动, 需转 psycopg:
                    db_url_psycopg = db_url.replace('postgresql+asyncpg://', 'postgresql+psycopg://')

    Args:
        parent_context: 注入各 Agent 的共享 context (handoff_targets / tools / system_prompt)

    Returns:
        CompiledStateGraph — swarm 编排引擎
    """
    from langgraph.checkpoint.memory import MemorySaver
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.agents.swarm_v20.route import route_node

    s = get_settings()

    agent_instances = get_agent_instances()
    subgraphs = await _build_agent_subgraphs(agent_instances, parent_context or {})

    swarm = StateGraph(SwarmState)
    swarm.add_node("route", route_node)

    for slug in ALL_AGENT_SLUGS:
        swarm.add_node(slug, subgraphs[slug])

    swarm.add_edge(START, "route")

    checkpointer = await _resolve_checkpointer(s.database_url)

    compiled = swarm.compile(checkpointer=checkpointer)
    logger.info(
        f"[swarm_v20] compiled: {len(ALL_AGENT_SLUGS)} agents as subgraphs, "
        f"1 explicit edge (START→route), Command.PARENT handoff mode, "
        f"checkpointer={type(checkpointer).__name__}"
    )

    try:
        from agentportcore.engine.agents.swarm_v20.otel_middleware import attach_otel_listeners

        compiled = attach_otel_listeners(compiled)
        logger.info("[swarm_v20] OTel listeners attached ✅")
    except Exception as exc:
        logger.debug(f"[swarm_v20] OTel listeners skipped: {exc}")

    return compiled