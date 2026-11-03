"""[DEPRECATED] SwarmRouter — 自造轮询 handoff 模式 (V1)

⚠️  此模块已标记 deprecated, 请迁移到 swarm_v20.

旧架构 (本模块):
  - 自造 while loop 轮询检测 JSON handoff payload
  - 外部 post_execute 拦截 → 手动切换 agent
  - 串行 handoff 链无 checkpoint 隔离

新架构 (swarm_v20):
  - LangGraph Command.PARENT 官方 handoff
  - 零 wrapper、零 post_execute、零条件边
  - Send 并行 + AsyncPostgresSaver checkpoint
  - MetaAgentRouterV2 复杂度感知路由

迁移: 设置 `AGENTPORTCORE_SWARM_V20_MODE=on`, 或直接导入 swarm_v20.build_swarm_graph.
"""
from __future__ import annotations

import warnings

warnings.warn(
    "agentportcore.engine.agents.swarm.router is deprecated. "
    "Use swarm_v20 (LangGraph Command.PARENT official handoff) instead. "
    "Set AGENTPORTCORE_SWARM_V20_MODE=on to enable.",
    DeprecationWarning,
    stacklevel=2,
)

import contextlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.agents.base import BaseAgent


@dataclass
class HandoffPolicy:
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    _explicit_deny_all: bool = False

    @classmethod
    def allow_all(cls) -> HandoffPolicy:
        return cls()

    @classmethod
    def deny_all(cls) -> HandoffPolicy:
        return cls(_explicit_deny_all=True)

    def is_allowed(self, source: str, target: str) -> bool:
        if target == source:
            return False
        if self._explicit_deny_all:
            return False
        if target in self.deny:
            return False
        return not (self.allow and target not in self.allow)


def create_handoff_tool(*, agent_name: str, description: str | None = None):
    """创建一个 LangChain handoff tool，让 Agent 可以动态 handoff 到另一个 Agent。

    用法：
        billing_handoff = create_handoff_tool(
            agent_name="BillingAgent",
            description="当用户询问账单、付费、发票等问题时 handoff 到此 Agent"
        )
        # 将 billing_handoff 加入到 TriageAgent 的 tools 列表中

    当 LLM 决定 handoff 时，它会调用此 tool，返回一个特殊的 handoff payload，
    由 SwarmRouter 接收并路由到目标 Agent。
    """

    tool_desc = description or f"Handoff to {agent_name} when this agent cannot handle the request"

    try:
        from langchain_core.tools import tool as lc_tool

        @lc_tool
        def handoff_to_agent(reason: str = "") -> str:
            """Handoff the current conversation to another specialized agent."""
            import asyncio
            import json

            with contextlib.suppress(RuntimeError):
                asyncio.get_event_loop()

            payload = json.dumps(
                {
                    "type": "handoff",
                    "target_agent": agent_name,
                    "reason": reason,
                },
                ensure_ascii=False,
            )
            logger.info(f"[Swarm] handoff tool called: target={agent_name}, reason={reason[:100]}")
            return payload

        handoff_to_agent.__name__ = f"handoff_to_{agent_name.lower()}"
        handoff_to_agent.__doc__ = tool_desc
        return handoff_to_agent

    except ImportError:
        logger.warning("langchain_core not available, handoff tool not created")

        def _fallback_handoff_tool(reason: str = "") -> str:
            import json

            return json.dumps(
                {"type": "handoff", "target_agent": agent_name, "reason": reason},
                ensure_ascii=False,
            )

        return _fallback_handoff_tool


class SwarmRouter:
    """去中心化多Agent编排路由（Swarm 模式）

    与 Supervisor 模式的区别：
    - Supervisor: 中心化调度，一个 Agent 分发任务给其他 Agent
    - Swarm: 每个 Agent 自己决定 handoff 给谁，去中心化路由

    实现方式：
    1. 为每个 Agent 创建指向其他 Agent 的 handoff tool
    2. Agent 可以在执行中调用 handoff tool
    3. SwarmRouter 检测 handoff payload，自动切换到目标 Agent
    4. handoff 过程保留消息历史，目标 Agent 看到完整上下文
    """

    def __init__(self) -> None:
        self._agents: dict[str, BaseAgent] = {}
        self._handoff_tools: dict[str, list] = {}
        self._policies: dict[str, HandoffPolicy] = {}

    def register_agent(
        self,
        agent: BaseAgent,
        *,
        handoff_targets: list[str] | None = None,
        handoff_policy: HandoffPolicy | None = None,
    ) -> None:
        self._agents[agent.id] = agent
        policy = handoff_policy or (
            HandoffPolicy(allow=[t for t in (handoff_targets or []) if t != agent.id])
            if handoff_targets
            else HandoffPolicy.allow_all()
        )
        self._policies[agent.id] = policy
        tools = []
        if policy.allow:
            for target in policy.allow:
                if target != agent.id:
                    tools.append(create_handoff_tool(agent_name=target))
        elif not policy.allow and not policy.deny:
            for other_id in self._agents:
                if other_id != agent.id and policy.is_allowed(agent.id, other_id):
                    tools.append(create_handoff_tool(agent_name=other_id))
        self._handoff_tools[agent.id] = tools

    def set_policy(self, agent_id: str, policy: HandoffPolicy) -> None:
        self._policies[agent_id] = policy

    def get_policy(self, agent_id: str) -> HandoffPolicy:
        return self._policies.get(agent_id, HandoffPolicy.allow_all())

    def is_handoff_allowed(self, source: str, target: str) -> bool:
        if target not in self._agents:
            return False
        policy = self._policies.get(source, HandoffPolicy.allow_all())
        return policy.is_allowed(source, target)

    def get_handoff_tools(self, agent_id: str) -> list:
        return self._handoff_tools.get(agent_id, [])

    def list_agents(self) -> list[str]:
        return list(self._agents.keys())

    async def run_swarm(
        self,
        *,
        start_agent_id: str,
        messages: list,
        context: dict | None = None,
        max_handoffs: int = 5,
        config: dict | None = None,
        inject_domain_tools_flag: bool = True,
    ) -> dict[str, Any]:
        context = context or {}
        config = config or {}
        current_agent_id = start_agent_id
        handoff_count = 0
        handoff_history: list[dict[str, str]] = []

        if inject_domain_tools_flag and not context.get("_domain_tools_injected"):
            from agentportcore.engine.agents.domain_tools import inject_domain_tools

            uid = context.get("uid") or "default-user"
            existing_tools = list(context.get("tools") or [])
            context["tools"] = inject_domain_tools(existing_tools, uid=uid)
            context["_domain_tools_injected"] = True

        while current_agent_id in self._agents:
            if handoff_count > max_handoffs:
                logger.warning(f"Swarm: max handoffs ({max_handoffs}) reached, forcing final agent")
                break

            agent = self._agents[current_agent_id]
            graph = await agent.get_graph(context=context)

            result = await graph.ainvoke({"messages": messages}, config=config)

            result_messages = result.get("messages", [])
            if result_messages and len(result_messages) > len(messages):
                new_msgs = result_messages[len(messages):]
                messages.extend(new_msgs)

            last_msg = result_messages[-1] if result_messages else None

            if last_msg is None:
                break

            content = last_msg.content if hasattr(last_msg, "content") else str(last_msg)

            import json as _json

            try:
                parsed = _json.loads(content) if isinstance(content, str) and content.startswith("{") else None
            except _json.JSONDecodeError:
                parsed = None

            is_handoff = parsed and isinstance(parsed, dict) and parsed.get("type") == "handoff"

            if is_handoff:
                target = parsed.get("target_agent", "")
                reason = parsed.get("reason", "")
                handoff_history.append({"from": current_agent_id, "to": target, "reason": reason})
                logger.info(f"Swarm handoff #{handoff_count + 1}: {current_agent_id} → {target} ({reason[:80]})")

                if not self.is_handoff_allowed(current_agent_id, target):
                    policy = self._policies.get(current_agent_id, HandoffPolicy.allow_all())
                    logger.warning(
                        f"Swarm: handoff ACL denied {current_agent_id} → {target} "
                        f"(allow={policy.allow}, deny={policy.deny})"
                    )
                    continue

                current_agent_id = target
                handoff_count += 1
                continue
            else:
                logger.info(f"Swarm: agent {current_agent_id} produced final output, no handoff")
                return {
                    "output": content,
                    "final_agent": current_agent_id,
                    "handoff_count": handoff_count,
                    "handoff_history": handoff_history,
                }

        return {
            "output": content if last_msg else "",
            "final_agent": current_agent_id,
            "handoff_count": handoff_count,
            "handoff_history": handoff_history,
        }


swarm_router = SwarmRouter()