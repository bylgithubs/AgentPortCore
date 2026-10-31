"""Phase 6: PlannerAgent — LangGraph 骨架封装 NativeLLMPlanner + DagPlanBuilderV2 fallback.

设计: 独立 LangGraph CompiledStateGraph, 三节点 state → plan → adapt → output.
仅在 settings.enable_llm_native_planner=True 且 complexity >= threshold 时激活.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

try:
    from langgraph.graph import StateGraph, END
    _HAS_LANGGRAPH = True
except ImportError:
    _HAS_LANGGRAPH = False


@dataclass
class PlannerAgentState:
    query: str
    complexity_level: str = "L2"
    conversation_history: list[dict[str, str]] = field(default_factory=list)
    available_agents: list[str] = field(default_factory=list)
    baseline_plan: dict[str, Any] | None = None
    plan_result: Any = None
    adapt_result: Any = None
    final_plan: Any = None
    error: str | None = None


def _try_native_planner() -> Any:
    try:
        from agentportcore.engine.domain.dynamic.services.llm_native_planner import NativeLLMPlanner
        return NativeLLMPlanner()
    except Exception as exc:
        logger.debug("PlannerAgent NativeLLMPlanner unavailable: %s", exc)
        return None


def _try_plan_builder() -> Any:
    try:
        from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
        return DagPlanBuilderV2()
    except Exception as exc:
        logger.debug("PlannerAgent DagPlanBuilderV2 unavailable: %s", exc)
        return None


def _gate_native_enabled() -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings().enable_llm_native_planner
    except Exception:
        return False


def _gate_complexity_pass(level: str) -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings
        threshold = get_settings().native_planner_complexity_threshold or "L3"
        order = {"L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}
        return order.get(level, 0) >= order.get(threshold, 3)
    except Exception:
        return level in ("L3", "L4", "L5")


class PlannerAgent:
    """Phase 6: LangGraph 三节点规划器.

    - state_node: 检查开关 + 复杂度门控
    - plan_node: 调用 NativeLLMPlanner, 失败 fallback DagPlanBuilderV2
    - adapt_node: 有 baseline 时做 Plan Adaptation
    """

    def __init__(self) -> None:
        self._native = _try_native_planner()
        self._builder = _try_plan_builder()
        self._graph = self._build_graph() if _HAS_LANGGRAPH else None

    def _build_graph(self) -> Any:
        if not _HAS_LANGGRAPH:
            return None
        try:
            builder = StateGraph(PlannerAgentState)
            builder.add_node("state_node", self._state_node)
            builder.add_node("plan_node", self._plan_node)
            builder.add_node("adapt_node", self._adapt_node)
            builder.set_entry_point("state_node")
            builder.add_edge("state_node", "plan_node")
            builder.add_edge("plan_node", "adapt_node")
            builder.add_edge("adapt_node", END)
            return builder.compile()
        except Exception as exc:
            logger.warning("PlannerAgent LangGraph build failed: %s", exc)
            return None

    async def plan(
        self,
        query: str,
        *,
        complexity_level: str = "L2",
        conversation_history: list[dict[str, str]] | None = None,
        available_agents: list[str] | None = None,
        baseline_plan: dict[str, Any] | None = None,
    ) -> Any:
        """主入口: 根据开关选择 NativeLLMPlanner 或 DagPlanBuilderV2."""
        state = PlannerAgentState(
            query=query,
            complexity_level=complexity_level,
            conversation_history=conversation_history or [],
            available_agents=available_agents or [],
            baseline_plan=baseline_plan,
        )

        # LangGraph 路径
        if self._graph is not None and _gate_native_enabled() and _gate_complexity_pass(complexity_level):
            try:
                result = await self._graph.ainvoke(state)
                if getattr(result, "final_plan", None) is not None:
                    return result.final_plan
                if getattr(result, "plan_result", None) is not None:
                    return result.plan_result
            except Exception as exc:
                logger.warning("PlannerAgent LangGraph path failed, fallback: %s", exc)

        # 直接同步 fallback
        node_result = await self._plan_node(state)
        if isinstance(node_result, dict):
            return node_result.get("plan_result")
        return node_result

    def _state_node(self, state: PlannerAgentState) -> dict[str, Any]:
        if not _gate_native_enabled():
            logger.debug("PlannerAgent: native planner disabled via settings")
        return {"error": None}

    async def _plan_node(self, state: PlannerAgentState) -> dict[str, Any]:
        native_result = None
        if _gate_native_enabled() and _gate_complexity_pass(state.complexity_level) and self._native is not None:
            try:
                if state.baseline_plan is not None:
                    native_result = await self._native.plan_with_baseline(
                        query=state.query,
                        baseline_plan=state.baseline_plan,
                        conversation_history=state.conversation_history,
                        available_agents=state.available_agents,
                    )
                else:
                    native_result = await self._native.plan(
                        query=state.query,
                        conversation_history=state.conversation_history,
                        available_agents=state.available_agents,
                    )
                if native_result is not None:
                    logger.info("PlannerAgent NativeLLMPlanner success, nodes=%d",
                                len(getattr(native_result, "nodes", [])) or 0)
                    return {"plan_result": native_result}
            except Exception as exc:
                logger.warning("PlannerAgent NativeLLMPlanner failed: %s", exc)
                if not self._fallback_allowed():
                    return {"error": str(exc), "plan_result": None}

        # Fallback: DagPlanBuilderV2
        if self._builder is not None:
            try:
                builder_result = await self._builder.build_with_modes_async({'user_query': state.query})
                logger.info("PlannerAgent DagPlanBuilderV2 fallback success")
                return {"plan_result": builder_result}
            except Exception as exc:
                logger.warning("PlannerAgent DagPlanBuilderV2 also failed: %s", exc)
                return {"error": str(exc), "plan_result": None}

        return {"error": "no planner backend available", "plan_result": None}

    async def _adapt_node(self, state: PlannerAgentState) -> dict[str, Any]:
        plan = state.plan_result
        if plan is None or state.baseline_plan is None:
            return {"final_plan": plan}
        try:
            plan_dict = {"nodes": getattr(plan, "nodes", []) or []}
            adapt_result = await self._native.plan_with_baseline(
                query=state.query,
                baseline_plan=state.baseline_plan,
                conversation_history=state.conversation_history,
                available_agents=state.available_agents,
            ) if self._native else None
            return {"adapt_result": adapt_result, "final_plan": adapt_result or plan}
        except Exception as exc:
            logger.warning("PlannerAgent adapt_node skipped: %s", exc)
            return {"final_plan": plan}

    @staticmethod
    def _fallback_allowed() -> bool:
        try:
            from agentportcore.engine.config.settings import get_settings
            return get_settings().native_planner_fallback_to_builder
        except Exception:
            return True