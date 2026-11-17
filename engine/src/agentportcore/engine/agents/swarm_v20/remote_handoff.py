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

import logging
from typing import Any

from langchain_core.tools import BaseTool
from langchain_core.runnables import RunnableConfig

logger = logging.getLogger(__name__)

_remote_tool_cache: dict[str, BaseTool] = {}


def scan_remote_agents() -> list[str]:
    """从 AgentMarketRepository 发现 is_remote=True 的 agent slugs."""
    try:
        from agentportcore.engine.infrastructure.postgres.agent_market_repository import (
            agent_market_repository,
        )

        records = agent_market_repository.list_all()
        return [
            (r.slug or r.agent_id)
            for r in records
            if getattr(r, "is_remote", False)
        ]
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
        import functools

        from agentportcore.engine.domain.entities.tool_result import ToolResult, fail, ok

        async def _remote_execute(query: str, *, reason: str = ""):
            """执行远程 Agent 调用 via FederationPlanDispatcherV2."""
            from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import (
                FederationPlanDispatcherV2,
                DagNode,
            )

            try:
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
                text = (
                    f"[Federation dispatched] agent={target_slug}, "
                    f"task={result.a2a_task_id}, status={result.task_status}, "
                    f"reason={reason or 'swarm_v20 automatic handoff'}"
                )
                return ok(
                    text=text,
                    data={
                        "agent": target_slug,
                        "task_id": getattr(result, "a2a_task_id", None),
                        "status": getattr(result, "task_status", None),
                        "reason": reason,
                    },
                    metadata={"remote": True, "endpoint": remote_endpoint},
                )
            except Exception as exc:
                return fail(
                    error=str(exc),
                    text=f"[Federation dispatch failed] agent={target_slug}: {exc}",
                )

        @functools.wraps(_remote_execute)
        async def _wrapped(*args, **kwargs):
            result = await _remote_execute(*args, **kwargs)
            return result.to_llm_text(), result

        tool = StructuredTool.from_function(
            coroutine=_wrapped,
            name=f"handoff_to_{target_slug}",
            description=(
                f"[远程 Agent] 将请求 handoff 到 {target_slug} (运行在 Federation 远程引擎上). "
                f"适用场景: 该 Agent 的能力不在本地 swarm_v20 中可用, 需要跨引擎调度."
            ),
            response_format="content_and_artifact",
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
        "note": "Phase 26 Federation: remote agents are registered as StateGraph nodes "
                "and can be dispatched via LangGraph Send parallel alongside local agents.",
    }


def build_federation_dispatch_node(target_slug: str):
    """构造一个 async LangGraph node function, 包装 FederationPlanDispatcherV2.dispatch_v2.

    让远程 agent 可以像本地 agent 一样被 LangGraph Send 并行调度.
    返回的函数签名: async def(node_state, config) -> dict (符合 StateGraph.add_node 要求)

    Args:
        target_slug: 远程 agent 的 slug

    Returns:
        async function, 可传给 swarm.add_node(slug, fn)
    """

    async def _dispatch_node(state: dict, config: RunnableConfig | None = None) -> dict:
        """LangGraph node: 调度远程 agent via FederationPlanDispatcherV2."""
        from langchain_core.messages import AIMessage
        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import (
            FederationPlanDispatcherV2,
            DagNode,
        )

        messages = state.get("messages", [])
        last_user_content = ""
        for msg in reversed(messages):
            if isinstance(msg, dict):
                if msg.get("type") == "human":
                    last_user_content = msg.get("content", "")
                    break
            elif hasattr(msg, "type") and msg.type == "human":
                last_user_content = msg.content
                break

        if not last_user_content:
            last_user_content = "(remote dispatch without user context)"

        plan_id = (
            f"swarm_v20_federation_{target_slug}_"
            f"{abs(hash(last_user_content + str(config.get('configurable', {}).get('thread_id', '')))) % 10_000}"
        )

        try:
            dispatcher = FederationPlanDispatcherV2()
            node = DagNode(
                node_id=f"remote_{target_slug}",
                agent_slug=target_slug,
                description=last_user_content,
                depends_on=[],
            )
            result = await dispatcher.dispatch_v2(
                plan_id=plan_id,
                source_engine_id="swarm_v20",
                target_engine_id="auto_discover",
                nodes=[node],
            )
            status_info = (
                f"[Federation] agent={target_slug}, task={result.task_id}, "
                f"status={result.status}, plan_id={plan_id}"
            )
            logger.info(f"[swarm_v20_federation] {status_info}")
            return {
                "messages": [AIMessage(content=status_info)],
                "completed_agents": [target_slug],
            }
        except Exception as exc:
            err_info = f"[Federation] agent={target_slug} FAILED: {exc}, plan_id={plan_id}"
            logger.warning(f"[swarm_v20_federation] {err_info}")
            return {
                "messages": [AIMessage(content=err_info)],
                "completed_agents": [target_slug],
            }

    _dispatch_node.__name__ = f"federation_dispatch_{target_slug}"
    _dispatch_node.__qualname__ = f"federation_dispatch_{target_slug}"
    return _dispatch_node

def register_mock_remote_agents(*slugs: str) -> list[str]:
    """注册 mock 远程 Agent 到 AgentMarketRepository —— 开发/测试用.

    生产环境应通过 /v1/federation/agents 注册真实远程 Agent,
    此函数用于本地 E2E 验证 swarm_v20 + Send 并行 + Federation 混合调度链路.

    Args:
        *slugs: 远程 agent 的 slug, 默认注册 ("financial_advisor", "hr_policy_expert")

    Returns:
        实际注册成功的 slug 列表
    """
    if not slugs:
        slugs = ("financial_advisor", "hr_policy_expert")

    try:
        from agentportcore.engine.infrastructure.postgres.agent_market_repository import (
            agent_market_repository,
            AgentRecord,
        )

        registered: list[str] = []
        for slug in slugs:
            record = AgentRecord(
                agent_id=f"remote_{slug}",
                slug=slug,
                name=f"Remote {slug.replace('_', ' ').title()}",
                description=f"Mock 远程 Agent — {slug}",
                capabilities=["consulting", slug],
                endpoint=f"http://mock-remote-{slug}:8080/a2a",
                owner="federation-mock",
                is_remote=True,
                tags=["mock", "federation", "swarm_v20"],
            )
            agent_market_repository.register(record)
            registered.append(slug)
            logger.info(f"[swarm_v20_federation] registered mock remote agent → {slug}")

        return registered

    except Exception as e:
        logger.warning(f"[swarm_v20_federation] register_mock_remote_agents failed: {e}")
        return []


def unregister_remote_agent(slug: str) -> bool:
    """注销远程 Agent —— 方便测试清理."""
    try:
        from agentportcore.engine.infrastructure.postgres.agent_market_repository import (
            agent_market_repository,
        )
        return agent_market_repository.unregister(f"remote_{slug}")
    except Exception:
        return False