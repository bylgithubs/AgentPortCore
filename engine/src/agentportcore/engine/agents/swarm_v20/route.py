"""route_node — 基于 MetaAgentRouterV2 复杂度感知路由 + Send 并行 + tool_acl 裁剪.

4 种场景分流:
  1. L1 → simple → chatbot 直接串行
  2. L2/L3 + 单 target → target subgraph 串行 (支持内部 Command.PARENT handoff)
  3. L3/L4 + 多 target → Send 并行 (handoff_tools 通过 tool_acl 裁剪避免 goto 冲突)
  4. L4 critical → 预留 deep_agent (Phase 3 实现)
"""

import re
from typing import Any

from langgraph.types import Command, Send
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from loguru import logger

from agentportcore.engine.agents.state import SwarmState
from agentportcore.engine.agents.router import router as meta_router
from agentportcore.engine.config.settings import get_settings


ALL_AGENT_SLUGS: list[str] = [
    "chatbot", "legal_reviewer", "risk_assessor", "critic",
    "deep_researcher", "subagent", "deep_agent",
]

_REGISTERED_SWARM_SLUGS: list[str] = ALL_AGENT_SLUGS.copy()

BLOCK_HANDOFF: dict[str, Any] = {
    "block_tools": [f"handoff_to_{s}" for s in ALL_AGENT_SLUGS],
}

_PG_CONFIG_TTL_SECS = 30
_pg_config_cache: dict[str, Any] = {"data": None, "loaded_at": 0.0}


async def _load_parallel_groups_from_pg() -> list[dict[str, Any]]:
    """查询 parallel_groups_v20 表, 返回启用的并行分组配置.

    30s TTL 内存缓存 — 热加载触发时 invalidate. PG 不可用时返回空列表.
    """
    import time

    now = time.monotonic()
    if _pg_config_cache["data"] and (now - _pg_config_cache["loaded_at"]) < _PG_CONFIG_TTL_SECS:
        return _pg_config_cache["data"]

    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    if not s.database_url:
        return []

    psycopg_url = s.database_url.replace("postgresql+asyncpg://", "postgresql://")
    psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")

    try:
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(psycopg_url) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT name, strategy, agent_slugs, tool_acl
                    FROM agentportcore.parallel_groups_v20
                    WHERE enabled = TRUE
                    ORDER BY priority ASC, updated_at DESC
                    """
                )
                rows = await cur.fetchall()
    except Exception as exc:
        logger.debug(f"[swarm_v20] parallel_groups_v20 query failed (fallback defaults): {exc}")
        return []

    groups = []
    for row in rows:
        groups.append({
            "name": row[0],
            "strategy": row[1],
            "agent_slugs": row[2] or [],
            "tool_acl": row[3] or {},
        })

    _pg_config_cache["data"] = groups
    _pg_config_cache["loaded_at"] = now
    return groups


async def _get_enabled_agent_slugs() -> list[str]:
    """从 PG + 默认列表 + Federation 远程注册合并可用的 agent slugs."""
    groups = await _load_parallel_groups_from_pg()
    if groups:
        merged: set[str] = set()
        for g in groups:
            for slug in g["agent_slugs"]:
                if slug in ALL_AGENT_SLUGS:
                    merged.add(slug)
        if merged:
            merged.add("chatbot")
            merged.add("deep_agent")
    else:
        merged = set(ALL_AGENT_SLUGS)
    for rslug in _REGISTERED_SWARM_SLUGS:
        if rslug not in ALL_AGENT_SLUGS:
            merged.add(rslug)
    return sorted(merged)


def _extract_last_user_message(messages: list[Any]) -> str:
    """从 LangGraph messages 中提取最后一条用户消息文本."""
    if not messages:
        return ""
    last = messages[-1]
    if isinstance(last, HumanMessage):
        content = last.content
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return " ".join(
                c.get("text", "") if isinstance(c, dict) else str(c)
                for c in content
                if isinstance(c, (str, dict))
            )
    return str(last)


def _slug_from_agent_class_name(class_name: str) -> str:
    """把 Agent 类名转成 swarm node slug.

    项目里的约定:
      ChatbotAgent → chatbot
      LegalReviewerAgent → legal_reviewer
      RiskAssessorAgent → risk_assessor
      CriticAgent → critic
      DeepResearcherAgent → deep_researcher
      SubAgent → subagent
      DeepAgent → deep_agent (deepagents 官方)
    """
    mapping = {
        "ChatbotAgent": "chatbot",
        "LegalReviewerAgent": "legal_reviewer",
        "RiskAssessorAgent": "risk_assessor",
        "CriticAgent": "critic",
        "DeepResearcherAgent": "deep_researcher",
        "SubAgent": "subagent",
        "DeepAgent": "deep_agent",
    }
    if class_name in mapping:
        return mapping[class_name]
    snake = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', class_name).lower()
    return snake.replace("_agent", "").replace("agent", "")


def _is_l4(c: str) -> bool:
    """判定是否 L4 超复杂度 — 走 deep_agent."""
    return c in ("L4", "critical", "deep", "ultra")


async def route_node(state: SwarmState, config: RunnableConfig | None = None) -> Command:
    """复杂度感知路由节点 — 每个 swarm 请求只执行一次, 决定后续 subgraph 执行路径."""
    messages = state.get("messages", [])
    trace_id = (config or {}).get("metadata", {}).get("thread_id") or (config or {}).get("configurable", {}).get("thread_id", "unknown")
    user_query = _extract_last_user_message(messages)

    try:
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer
        _route_span = tracer.start_span(
            "swarm_v20.route.route_node",
            trace_id=trace_id,
            attributes={"query": user_query[:200] if user_query else ""},
        )
    except Exception:
        tracer = None
        _route_span = None

    s = get_settings()
    default_agent = s.swarm_default_agent or "chatbot"
    enabled_slugs = await _get_enabled_agent_slugs()

    try:
        decision = await meta_router.route(user_query)
    except Exception as e:
        logger.warning(f"[swarm_v20] MetaAgentRouterV2.route failed, fallback to {default_agent}: {e}")
        if _route_span is not None:
            _route_span.set_attribute("route.success", False)
            _route_span.set_attribute("route.error", str(e)[:300])
            _route_span.set_attribute("route.target", default_agent)
            _route_span.set_attribute("route.mode", "single")
            tracer.end_span_safe(_route_span)
        return Command(
            goto=default_agent,
            update={"complexity_level": "L1_fallback", "active_agent": default_agent},
        )

    primary_slug = _slug_from_agent_class_name(decision.primary_agent)
    complexity = decision.complexity_level or "L1"

    if _is_l4(complexity):
        logger.info(f"[swarm_v20] route → deep_agent (complexity={complexity}, mode=deep)")
        if _route_span is not None:
            _route_span.set_attribute("route.success", True)
            _route_span.set_attribute("route.target", "deep_agent")
            _route_span.set_attribute("route.mode", "deep")
            _route_span.set_attribute("route.complexity", complexity)
            tracer.end_span_safe(_route_span)
        return Command(
            goto="deep_agent",
            update={"complexity_level": complexity, "active_agent": "deep_agent"},
        )

    if primary_slug not in enabled_slugs:
        logger.debug(
            f"[swarm_v20] primary_agent '{decision.primary_agent}' → slug '{primary_slug}' "
            f"not in enabled swarm nodes, fallback to {default_agent}"
        )
        primary_slug = default_agent

    completed = set(state.get("completed_agents") or [])
    pending = [primary_slug]
    if decision.sub_agents:
        for cls_name in decision.sub_agents:
            slug = _slug_from_agent_class_name(cls_name)
            if slug in enabled_slugs and slug not in completed and slug not in pending:
                pending.append(slug)

    if complexity in ("L1", "simple") or len(pending) == 1:
        target = pending[0] if pending else default_agent
        logger.info(f"[swarm_v20] route → {target} (complexity={complexity}, mode=single)")
        if _route_span is not None:
            _route_span.set_attribute("route.success", True)
            _route_span.set_attribute("route.target", target)
            _route_span.set_attribute("route.mode", "single")
            _route_span.set_attribute("route.complexity", complexity)
            tracer.end_span_safe(_route_span)
        return Command(
            goto=target,
            update={"complexity_level": complexity, "active_agent": target},
        )

    _send_trace_id = trace_id or state.get("thread_id", f"parallel_{complexity}_{len(pending)}")
    if len(pending) > 1:
        send_calls = [
            Send(
                slug,
                {
                    "messages": messages,
                    "tool_acl": BLOCK_HANDOFF,
                    "_trace_id": _send_trace_id,
                },
            )
            for slug in pending
        ]
        logger.info(
            f"[swarm_v20] route → Send parallel({','.join(pending)}) "
            f"(complexity={complexity}, handoff_tools blocked to avoid goto conflict, trace_id={_send_trace_id})"
        )
        if _route_span is not None:
            _route_span.set_attribute("route.success", True)
            _route_span.set_attribute("route.targets", ",".join(pending))
            _route_span.set_attribute("route.mode", "parallel")
            _route_span.set_attribute("route.complexity", complexity)
            tracer.end_span_safe(_route_span)
        return Command(
            goto=send_calls,
            update={
                "complexity_level": complexity,
                "parallel_group_id": f"parallel_{complexity}_{len(pending)}",
            },
        )

    logger.info(f"[swarm_v20] route → {default_agent} (complexity={complexity}, fallback)")
    if _route_span is not None:
        _route_span.set_attribute("route.success", True)
        _route_span.set_attribute("route.target", default_agent)
        _route_span.set_attribute("route.mode", "single_fallback")
        _route_span.set_attribute("route.complexity", complexity)
        tracer.end_span_safe(_route_span)
    return Command(
        goto=default_agent,
        update={"complexity_level": complexity, "active_agent": default_agent},
    )