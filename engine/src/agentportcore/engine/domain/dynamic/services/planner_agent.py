"""Phase 6 + Phase 11: PlannerAgent — LangGraph 骨架 + Supervisor While-Loop.

Phase 6 (已落地): state → plan → adapt → END (线性三节点).
Phase 11 (本方案): 追加 exec → supervise → replan → finalize, 形成循环.

Supervisor 决策分支:
  CONTINUE → exec_node (继续执行下一 wave)
  REPLAN   → replan_node → exec_node (局部重规划后继续)
  ADAPT    → plan_node (整体重新规划)
  FINISH   → finalize_node → END
  ABORT    → END

enable_supervisor_loop=False 时走 Phase 6 原路径, 完全向后兼容.

⚠️ 迁移说明 (2026-11):
  PlannerAgent + SubagentExecutor 是 Phase 11 DAG 流水线架构的核心.
  已被 swarm_v20 (LangGraph Command.PARENT + Send 并行) 取代作为主架构.
  swarm_v20 通过 route_node → Send(sub_agents) 自动实现 DAG 拓扑,
  不再需要显式的 plan/supervise/replan 循环.

  本模块保留用于:
  1. DagPlan 手动执行场景 (用户显式指定 DAG 拓扑)
  2. FederationPlanDispatcherV2 远程 Agent 编排 (Phase 26)
  3. 渐进迁移期间双轨并行 (swarm_v20_mode=shadow)

  新功能开发请优先使用 swarm_v20 架构:
    - 本地多 Agent 协作: swarm_v20/swarm.py
    - SubAgent 嵌套: base.py handoff_to() → Command.PARENT
    - 并行 dispatch: route_node → langgraph.types.Send
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

StateGraph = None
END = None

try:
    from langgraph.graph import END, StateGraph
    _HAS_LANGGRAPH = True
except ImportError:
    _HAS_LANGGRAPH = False


def _get_settings() -> Any:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings()
    except Exception:
        return None


def _try_native_planner() -> Any | None:
    try:
        from agentportcore.engine.domain.dynamic.services.llm_native_planner import NativeLLMPlanner
        return NativeLLMPlanner()
    except Exception as exc:
        logger.debug("PlannerAgent NativeLLMPlanner unavailable: %s", exc)
        return None


def _try_plan_builder() -> Any | None:
    try:
        from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
        return DagPlanBuilderV2()
    except Exception as exc:
        logger.debug("PlannerAgent DagPlanBuilderV2 unavailable: %s", exc)
        return None


def _try_batch_replanner() -> Any | None:
    try:
        from agentportcore.engine.domain.dynamic.services.batch_replanner import BatchReplanner
        return BatchReplanner()
    except Exception as exc:
        logger.debug("PlannerAgent BatchReplanner unavailable: %s", exc)
        return None


def _try_supervisor_llm() -> Any | None:
    """Phase 11: 尝试获取 LLM provider 用于 Supervisor 决策."""
    try:
        from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
        _factory = get_llm_factory()
        if _factory is not None:
            return _factory.create_llm()
        return None
    except Exception as exc:
        logger.debug("PlannerAgent Supervisor LLM unavailable: %s", exc)
        return None


def _gate_native_enabled() -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings().enable_llm_native_planner
    except Exception:
        return False


def _gate_supervisor_enabled() -> bool:
    s = _get_settings()
    if s is None:
        return False
    return bool(getattr(s, "enable_supervisor_loop", False))


def _gate_complexity_pass(level: str) -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings
        threshold = get_settings().native_planner_complexity_threshold or "L3"
        order = {"L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}
        return order.get(level, 0) >= order.get(threshold, 3)
    except Exception:
        return level in ("L3", "L4", "L5")


@dataclass
class PlannerAgentState:
    """Phase 6 原始状态 (保持不变, 向后兼容)."""
    query: str
    complexity_level: str = "L2"
    conversation_history: list[dict[str, str]] = field(default_factory=list)
    available_agents: list[str] = field(default_factory=list)
    baseline_plan: dict[str, Any] | None = None
    plan_result: Any = None
    adapt_result: Any = None
    final_plan: Any = None
    error: str | None = None


@dataclass
class PlannerAgentSupervisorState:
    """Phase 11: SupervisorLoop 扩展状态, 继承 Phase 6 基础字段."""
    query: str
    complexity_level: str = "L2"
    conversation_history: list[dict[str, str]] = field(default_factory=list)
    available_agents: list[str] = field(default_factory=list)
    baseline_plan: Any = None
    plan_result: Any = None
    adapt_result: Any = None
    final_plan: Any = None
    error: str | None = None

    # Phase 11 新增
    iteration: int = 0
    max_iterations: int = 8
    current_wave_index: int = 0
    execution_results: list[Any] = field(default_factory=list)
    failed_nodes: list[Any] = field(default_factory=list)
    replan_count: int = 0
    supervisor_decision: str | None = None
    supervisor_rationale: str = ""
    suggested_action: str | None = None
    execution_started_at: float = field(default_factory=time.time)
    execution_elapsed_ms: int = 0
    session: Any = None
    blackboard: Any = None
    ctx: dict[str, Any] = field(default_factory=dict)


class PlannerAgent:
    """Phase 6 + Phase 11: LangGraph 双模式 Planner.

    ⚠️ DEPRECATED (2026-11-03, Phase 5):
      PlannerAgent 已被 swarm_v20 (LangGraph Command.PARENT + Send 并行) 取代作为主架构.
      请使用 swarm_v20/swarm.py build_swarm_graph() + base.py handoff_to().

      保留用于: DagPlan 手动执行 (swarm_v20_mode=off), FederationPlanDispatcherV2 (Phase 26).

    - 模式 A (默认): PlannerAgentState → 线性三节点 → END (Phase 6 路径)
    - 模式 B (enable_supervisor_loop=True): PlannerAgentSupervisorState → 循环七节点 → END (Phase 11 路径)
    """

    def __init__(self) -> None:
        import warnings
        warnings.warn(
            "PlannerAgent is DEPRECATED — use swarm_v20 instead. "
            "See notes/20261103-2-LangGraph-Command.PARENT官方Handoff多Agent编排终极实施方案.md",
            DeprecationWarning,
            stacklevel=2,
        )
        self._native = _try_native_planner()
        self._builder = _try_plan_builder()
        self._batch_replanner = _try_batch_replanner()
        self._graph = self._build_graph() if _HAS_LANGGRAPH else None
        self._supervisor_graph = self._build_supervisor_graph() if _HAS_LANGGRAPH else None
        # ── Phase 25-30 延迟初始化实例属性 ──
        self._phase25_pregel_executor = self._try_phase25_pregel_executor()
        self._phase26_a2a_dispatcher = self._try_phase26_a2a_dispatcher()
        self._phase27_reflection_db = self._try_phase27_reflection_db()
        self._phase28_span_builder = self._try_phase28_span_builder()
        self._phase29_cognitive = self._try_phase29_cognitive()
        self._phase30_patch_applicator = self._try_phase30_patch_applicator()

    # ── Phase 25: PregelExecutor 延迟初始化 ──
    @staticmethod
    def _try_phase25_pregel_executor() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            s = _gs()
            if not getattr(s, "enable_pregel_execution", False):
                return None
            from agentportcore.engine.domain.dynamic.services.pregel_executor import PregelExecutor
            pe = PregelExecutor()
            logger.info("Phase 25 PregelExecutor initialized (compile_to_pregel=True)")
            return pe
        except Exception as exc:
            logger.debug("Phase 25 PregelExecutor init skipped: %s", exc)
            return None

    # ── Phase 26: A2A FederationPlanDispatcherV2 延迟初始化 ──
    @staticmethod
    def _try_phase26_a2a_dispatcher() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            s = _gs()
            if not getattr(s, "enable_a2a_aligned_dispatcher", False):
                return None
            logger.info("Phase 26 A2A FederationPlanDispatcherV2 placeholder")
            return None
        except Exception as exc:
            logger.debug("Phase 26 A2A dispatcher init skipped: %s", exc)
            return None

    # ── Phase 27: ReflectionDatabase 延迟初始化 ──
    @staticmethod
    def _try_phase27_reflection_db() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            s = _gs()
            if not getattr(s, "enable_reflection_database", False):
                return None
            from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase
            rd = ReflectionDatabase(enabled=True, run_store_enabled=True, wave_store_enabled=True, vector_backend="pgvector")
            logger.info("Phase 27 ReflectionDatabase initialized (enabled=True, run_store=True, wave_store=True, pg_backend=%s)", rd._pg_backend_available)
            return rd
        except Exception as exc:
            logger.debug("Phase 27 ReflectionDatabase init skipped: %s", exc)
            return None

    # ── Phase 28: OTel SixLayerSpanBuilder 延迟初始化 ──
    @staticmethod
    def _try_phase28_span_builder() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            s = _gs()
            if not getattr(s, "enable_otel_full_chain_trace", False):
                return None
            from agentportcore.engine.infrastructure.observability.otel_tracer import Phase28SixLayerSpanBuilder
            sb = Phase28SixLayerSpanBuilder()
            logger.info("Phase 28 OTel SixLayerSpanBuilder initialized")
            return sb
        except Exception as exc:
            logger.debug("Phase 28 OTel span builder init skipped: %s", exc)
            return None

    # ── Phase 29: CognitiveReflectionLoop 延迟初始化 ──
    @staticmethod
    def _try_phase29_cognitive() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            s = _gs()
            if not getattr(s, "enable_cognitive_reflection", False):
                return None
            from agentportcore.engine.domain.dynamic.services.cognitive_reflection import CognitiveReflectionLoop
            cr = CognitiveReflectionLoop()
            logger.info("Phase 29 CognitiveReflectionLoop initialized")
            return cr
        except Exception as exc:
            logger.debug("Phase 29 CognitiveReflection init skipped: %s", exc)
            return None

    # ── Phase 30: DagPlanPatchApplicatorV2 延迟初始化 ──
    @staticmethod
    def _try_phase30_patch_applicator() -> Any | None:
        try:
            from agentportcore.engine.config.settings import get_settings as _gs
            s = _gs()
            if not getattr(s, "enable_patch_applicator_v2", False):
                return None
            from agentportcore.engine.domain.dynamic.services.patch_applicator import DagPlanPatchApplicatorV2
            pa = DagPlanPatchApplicatorV2()
            logger.info("Phase 30 DagPlanPatchApplicatorV2 initialized")
            return pa
        except Exception as exc:
            logger.debug("Phase 30 PatchApplicatorV2 init skipped: %s", exc)
            return None
    def _build_graph(self) -> Any:
        """Phase 6 线性三节点 (保持不变)."""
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

    def _build_supervisor_graph(self) -> Any:
        """Phase 11: Supervisor While-Loop 七节点图."""
        try:
            builder = StateGraph(PlannerAgentSupervisorState)
            builder.add_node("state_node", self._supervisor_state_node)
            builder.add_node("plan_node", self._plan_node_supervisor)
            builder.add_node("exec_node", self._exec_node)
            builder.add_node("supervise_node", self._supervise_node)
            builder.add_node("replan_node", self._replan_node)
            builder.add_node("finalize_node", self._finalize_node)

            builder.set_entry_point("state_node")
            builder.add_edge("state_node", "plan_node")
            builder.add_edge("plan_node", "exec_node")
            builder.add_edge("exec_node", "supervise_node")
            builder.add_conditional_edges("supervise_node", self._supervisor_gate, {
                "CONTINUE": "exec_node",
                "REPLAN": "replan_node",
                "ADAPT": "plan_node",
                "FINISH": "finalize_node",
                "ABORT": END,
            })
            builder.add_edge("replan_node", "exec_node")
            builder.add_edge("finalize_node", END)
            return builder.compile()
        except Exception as exc:
            logger.warning("PlannerAgent Supervisor LangGraph build failed: %s", exc)
            return None

    # ── Phase 11 SupervisorLoop 入口 ──────────────────────────
    async def run_supervisor_loop(
        self,
        query: str,
        *,
        complexity_level: str = "L2",
        conversation_history: list[dict[str, str]] | None = None,
        available_agents: list[str] | None = None,
        baseline_plan: Any = None,
        session: Any = None,
        blackboard: Any = None,
        ctx: dict[str, Any] | None = None,
    ) -> PlannerAgentSupervisorState:
        """Phase 11: Supervisor While-Loop 主入口."""
        settings = _get_settings()
        state = PlannerAgentSupervisorState(
            query=query,
            complexity_level=complexity_level,
            conversation_history=conversation_history or [],
            available_agents=available_agents or [],
            baseline_plan=baseline_plan,
            session=session,
            blackboard=blackboard,
            ctx=ctx or {},
            max_iterations=getattr(settings, "supervisor_max_iterations", 8) if settings else 8,
        )

        # ── Phase 27/28: 初始化 ReflectionDatabase + OTel Span ──
        _run_id = ctx.get("run_id", "") if ctx else ""
        if _run_id:
            await self._phase27_record_run_start(state, _run_id)
            await self._phase28_start_run_span(state, _run_id)

        if self._supervisor_graph is not None:
            try:
                result = await self._supervisor_graph.ainvoke(state)
                try:
                    from agentportcore.engine.application.deps import event_bus as _eb
                    if _eb is not None and ctx and ctx.get("run_id"):
                        await _eb.publish(ctx["run_id"], "supervisor_loop_complete", {
                            "total_iterations": getattr(result, "iteration", 0),
                            "final_plan": getattr(result, "final_plan", None) is not None,
                        })
                except Exception:
                    pass
                return result
            except Exception as exc:
                logger.warning("PlannerAgent SupervisorGraph path failed, manual loop fallback: %s", exc)

        result = await self._manual_supervisor_loop(state)
        try:
            from agentportcore.engine.application.deps import event_bus as _eb
            if _eb is not None and ctx and ctx.get("run_id"):
                await _eb.publish(ctx["run_id"], "supervisor_loop_complete", {
                    "total_iterations": getattr(result, "iteration", 0),
                    "final_plan": getattr(result, "final_plan", None) is not None,
                })
        except Exception:
            pass
        return result


    # ── Phase 25: 尝试用 PregelExecutor 执行 DagPlan ──
    async def _phase25_try_pregel_execute(
        self,
        state: Any,
        plan: Any,
    ) -> dict[str, Any] | None:
        if self._phase25_pregel_executor is None or plan is None:
            return None
        try:
            nodes = getattr(plan, "nodes", None) or []
            if not nodes:
                return None
            compiled = await self._phase25_pregel_executor.compile_to_pregel(plan)
            if compiled is None or getattr(compiled, "execution_mode", "native") != "pregel":
                return None
            result = await self._phase25_pregel_executor.execute_compiled(
                compiled,
                initial_state={"wave_index": 0},
                enable_streaming=True,
            )
            if getattr(result, "success", False) or getattr(result, "execution_mode", "") == "pregel":
                node_results = getattr(result, "node_results", []) or []
                failed = [r for r in node_results if isinstance(r, dict) and r.get("status") in ("failed", "error")]
                logger.info("Phase 25 PregelExecutor executed %d nodes, %d failed", len(node_results), len(failed))
                return {
                    "wave_results": node_results,
                    "wave_failures": failed,
                    "next_wave_index": len(getattr(plan, "waves", []) or []),
                    "execution_mode": "pregel",
                    "elapsed_ms": getattr(result, "elapsed_ms", 0),
                }
            return None
        except Exception as exc:
            logger.debug("Phase 25 PregelExecutor execute skipped (fallback to DagExecutorV2): %s", exc)
            return None

    # ── Phase 27: ReflectionDatabase 集成方法 ──
    async def _phase27_record_run_start(self, state: Any, run_id: str) -> None:
        if self._phase27_reflection_db is None or not run_id:
            return
        try:
            await self._phase27_reflection_db.record_run_start(
                run_id=run_id,
                user_query=getattr(state, "query", ""),
                complexity_level=getattr(state, "complexity_level", "L2"),
                initial_plan=getattr(state, "baseline_plan", None),
            )
            logger.info("Phase 27 ReflectionDatabase record_run_start: run=%s, pg_backend=%s", run_id, self._phase27_reflection_db._pg_backend_available)
        except Exception as exc:
            logger.debug("Phase 27 ReflectionDatabase record_run_start skipped: %s", exc)

    async def _phase27_record_run_end(self, run_id: str, result: Any = None) -> None:
        if self._phase27_reflection_db is None or not run_id:
            return
        try:
            success = True
            final_plan = None
            total_latency_ms = 0.0
            if result is not None:
                if isinstance(result, dict):
                    success = result.get("success", True) and result.get("supervisor_decision", "") != "ABORT"
                    final_plan = result.get("final_plan", None)
                    total_latency_ms = result.get("elapsed_ms", 0.0)
                else:
                    success = getattr(result, "supervisor_decision", "") != "ABORT"
                    final_plan = getattr(result, "final_plan", None)
            await self._phase27_reflection_db.record_run_end(
                run_id=run_id, success=success, final_plan=final_plan, total_latency_ms=total_latency_ms,
            )
            logger.info("Phase 27 ReflectionDatabase record_run_end: run=%s, success=%s, pg_backend=%s", run_id, success, self._phase27_reflection_db._pg_backend_available)
        except Exception as exc:
            logger.debug("Phase 27 ReflectionDatabase record_run_end skipped: %s", exc)

    async def _phase27_record_wave_execution(self, run_id: str, wave_idx: int, iteration: int = 0, node_results: list = None, latency_ms: float = 0.0) -> None:
        if self._phase27_reflection_db is None or not run_id:
            return
        try:
            results = node_results or []
            completed = sum(1 for r in results if isinstance(r, dict) and r.get("status") == "completed")
            failed = sum(1 for r in results if isinstance(r, dict) and r.get("status") in ("failed", "error"))
            skipped = sum(1 for r in results if isinstance(r, dict) and r.get("status") == "skipped")
            await self._phase27_reflection_db.record_wave_execution(
                run_id=run_id, wave_index=wave_idx, iteration=iteration,
                node_results=results, completed_count=completed, failed_count=failed, skipped_count=skipped,
                latency_ms=latency_ms,
            )
            logger.debug("Phase 27 ReflectionDatabase wave_execution: run=%s, wave=%d, completed=%d, failed=%d", run_id, wave_idx, completed, failed)
        except Exception as exc:
            logger.debug("Phase 27 ReflectionDatabase wave_execution skipped: %s", exc)

    # ── Phase 28: OTel 全链路 Span 方法 ──
    async def _phase28_start_run_span(self, state: Any, run_id: str) -> Any:
        if self._phase28_span_builder is None:
            return None
        try:
            return await self._phase28_span_builder.start_run_span(run_id=run_id, query=getattr(state, "query", ""))
        except Exception:
            return None

    async def _phase28_end_run_span(self, span: Any, run_id: str, run_ctx: Any) -> None:
        if self._phase28_span_builder is None or span is None:
            return
        try:
            await self._phase28_span_builder.end_run_span(span=span, run_id=run_id, result=run_ctx)
        except Exception:
            pass

    # ── Phase 29: CognitiveReflection 触发 ──
    async def _phase29_trigger_cognitive_reflection(
        self, run_id: str, current_plan: Any, execution_results: list = None, wave_idx: int = 0
    ) -> Any | None:
        if self._phase29_cognitive is None or current_plan is None:
            return None
        try:
            cr = self._phase29_cognitive
            if hasattr(cr, "trigger_reflection"):
                reflection_result = await cr.trigger_reflection(
                    run_id=run_id, plan=current_plan, results=execution_results or [], wave_idx=wave_idx
                )
            else:
                reflection_result = await cr.reflect(
                    run_id=run_id, plan=current_plan, results=execution_results or [], wave_idx=wave_idx
                )
            if reflection_result is not None:
                suggested_patch = getattr(reflection_result, "suggested_plan_patch", None)
                if suggested_patch is not None:
                    logger.info("Phase 29 CognitiveReflection produced suggested_plan_patch for run=%s", run_id)
                return reflection_result
        except Exception as exc:
            logger.debug("Phase 29 CognitiveReflection trigger skipped: %s", exc)
        return None

    # ── Phase 30: DagPlanPatchApplicatorV2 应用 Patch ──
    async def _phase30_apply_plan_patch(
        self, run_id: str, current_plan: Any, patch: Any, *, source: str = "cognitive_reflection"
    ) -> Any | None:
        if self._phase30_patch_applicator is None or current_plan is None or patch is None:
            return None
        try:
            result = await self._phase30_patch_applicator.apply(
            dag_plan=current_plan, patch=patch, run_id=run_id, source=source
        )
            if getattr(result, "success", False):
                logger.info("Phase 30 DagPlanPatchApplicatorV2 applied patch for run=%s", run_id)
                return getattr(result, "new_plan", current_plan)
            else:
                logger.debug("Phase 30 DagPlanPatchApplicatorV2 apply failed: %s", getattr(result, "error", "unknown"))
                return current_plan
        except Exception as exc:
            logger.debug("Phase 30 PatchApplicatorV2 apply skipped: %s", exc)
            return current_plan
    async def run_supervisor_loop_cancellable(
        self,
        query: str,
        *,
        complexity_level: str = "L2",
        conversation_history: list[dict[str, str]] | None = None,
        available_agents: list[str] | None = None,
        cancel_check_interval_ms: int = 200,
    ) -> Any:
        """Phase 17: CancelledError 安全取消的 SupervisorLoop 版本.

        内部在每个 wave boundary 检查 asyncio.CancelledError.
        取消后返回已有的 SupervisorState (含 supervisor_decision="ABORT").
        """
        import asyncio as _asyncio
        try:
            return await self.run_supervisor_loop(
                query=query,
                complexity_level=complexity_level,
                conversation_history=conversation_history,
                available_agents=available_agents,
            )
        except _asyncio.CancelledError:
            from loguru import logger
            logger.info("run_supervisor_loop_cancellable caught CancelledError — returning partial")
            return {"cancelled": True, "supervisor_decision": "ABORT", "iteration": 0}

    async def _manual_supervisor_loop(self, state: PlannerAgentSupervisorState) -> PlannerAgentSupervisorState:
        """Phase 11: LangGraph 不可用时的纯 Python 手动循环.

        Phase 17: 支持 asyncio.CancelledError —— 在 wave 边界安全退出.
        """
        import asyncio as _asyncio
        try:
            return await self._supervisor_loop_inner(state)
        except _asyncio.CancelledError:
            logger.info("SupervisorLoop CancelledError caught at wave boundary, returning partial state")
            state.supervisor_decision = "ABORT"
            state.supervisor_rationale = "run cancelled at wave boundary (Phase 17 safe exit)"
            return state

    async def _supervisor_loop_inner(self, state: PlannerAgentSupervisorState) -> PlannerAgentSupervisorState:
        while state.iteration < state.max_iterations:
            state.iteration += 1
            state.execution_started_at = time.time()

            # Phase 17: CancelledError 安全取消边界 (Wave boundary)
            import asyncio as _asyncio
            try:
                task = _asyncio.current_task()
                if task is not None and task.cancelled():
                    logger.info("SupervisorLoop cancelled at wave boundary, iteration=%d", state.iteration)
                    break
            except RuntimeError:
                pass

            # Phase 11: 细粒度 event_bus —— iteration start
            await self._emit_event(state.ctx, "supervisor_iteration", {
                "iteration": state.iteration,
                "max_iterations": state.max_iterations,
                "wave_index": state.current_wave_index,
            })

            # Step 1: plan (if needed)
            if state.plan_result is None or state.supervisor_decision == "ADAPT":
                plan_res = await self._plan_node_supervisor(state)
                state.plan_result = plan_res.get("plan_result")
                state.final_plan = state.plan_result

                # Phase 19: PlanCompiler 四校验 + 三优化 —— NativePlanner 输出后、执行前的编译层
                plan_compiler_blocked = self._emit_plan_compiler_validate(state, state.plan_result)
                if plan_compiler_blocked and state.supervisor_decision != "REPLAN":
                    state.supervisor_decision = "REPLAN"
                    state.supervisor_rationale = (state.supervisor_rationale + " | " if state.supervisor_rationale else "") + "PlanCompiler: validation errors, forcing replan"

                # Phase 16: CausalGraph 自动校验 DagPlan —— 拦截无条件循环
                causal_blocked = self._emit_causal_graph_validate(state, state.plan_result)
                if causal_blocked and state.supervisor_decision != "REPLAN":
                    state.supervisor_decision = "REPLAN"
                    state.supervisor_rationale = (state.supervisor_rationale + " | " if state.supervisor_rationale else "") + "CausalGraph: unconditional cycle detected, forcing replan"

# Step 2: execute current wave
            exec_res = await self._exec_node(state)
            state.execution_results.extend(exec_res.get("wave_results", []))
            state.current_wave_index = exec_res.get("next_wave_index", state.current_wave_index)
            state.failed_nodes.extend(exec_res.get("wave_failures", []))

            # Phase 11: 细粒度 event_bus —— wave complete
            await self._emit_event(state.ctx, "supervisor_wave_complete", {
                "iteration": state.iteration,
                "wave_index": state.current_wave_index,
                "completed_count": len([r for r in exec_res.get("wave_results", []) if getattr(r, "status", "") != "failed"]),
                "failed_count": len(exec_res.get("wave_failures", [])),
            })

            # Phase 13: TieredBlackboard wave_private 自动写入
            self._emit_tiered_blackboard(state, exec_res)

            # Phase 18: Self-Reflection Loop —— 双层反思 (MetaCognition + QualitativeReflector)
            reflection_override = await self._emit_self_reflection(state, exec_res)

            # Step 3: supervise (decision gate)
            sup_res = await self._supervise_node(state)

            # Phase 18: Reflection 覆盖 Supervisor 原始决策
            if reflection_override is not None and reflection_override.suggested_action != "CONTINUE":
                sup_res["supervisor_decision"] = reflection_override.suggested_action
                sup_res["supervisor_rationale"] = (
                    (sup_res.get("supervisor_rationale", "") + " | " if sup_res.get("supervisor_rationale") else "")
                    + f"SelfReflection override (confidence={reflection_override.confidence:.2f}): {reflection_override.summary}"
                )
                logger.info(
                    "SelfReflection OVERRIDE: suggested=%s original=%s confidence=%.3f",
                    reflection_override.suggested_action,
                    sup_res.get("supervisor_decision", "?"),
                    reflection_override.confidence,
                )

            state.supervisor_decision = sup_res.get("supervisor_decision")
            state.supervisor_rationale = sup_res.get("supervisor_rationale", "")
            state.suggested_action = sup_res.get("suggested_action")

            # Phase 11: 细粒度 event_bus —— supervisor decision
            await self._emit_event(state.ctx, "supervisor_decision", {
                "iteration": state.iteration,
                "decision": state.supervisor_decision,
                "rationale": state.supervisor_rationale,
                "replan_count": state.replan_count,
            })

            # Phase 17: DeltaCheckpoint 自动保存 (enable_delta_checkpoint=True 时)
            await self._emit_delta_checkpoint(state)

            if state.supervisor_decision == "FINISH":
                break
            if state.supervisor_decision == "ABORT":
                break
            if state.supervisor_decision == "REPLAN":
                replan_res = await self._replan_node(state)
                state.plan_result = replan_res.get("plan_result", state.plan_result)
                state.final_plan = state.plan_result
                state.replan_count += replan_res.get("replan_delta", 0)
                await self._emit_event(state.ctx, "supervisor_replan_applied", {
                    "iteration": state.iteration,
                    "new_plan_nodes": len(getattr(state.plan_result, "nodes", []) or []),
                    "total_replans": state.replan_count,
                })
            if state.supervisor_decision == "CONTINUE":
                state.execution_elapsed_ms = int((time.time() - state.execution_started_at) * 1000)

        # Phase 23 C: PlanRegressionTest —— 循环结束后、finalize 前做基线对比
        await self._emit_plan_regression_test(state)

        final_res = await self._finalize_node(state)
        state.final_plan = final_res.get("final_plan", state.plan_result)
        return state

    async def _emit_event(self, ctx: dict | None, event_type: str, payload: dict) -> None:
        """Phase 11: 统一 event_bus 事件发布 helper (silent on failure)."""
        if not ctx or not ctx.get("run_id"):
            return
        try:
            from agentportcore.engine.application.deps import event_bus as _eb
            if _eb is not None:
                await _eb.publish(ctx["run_id"], event_type, payload)
        except Exception as exc:
            logger.debug("emit_event %s skipped: %s", event_type, exc)

    # ── Phase 11 七个节点实现 ────────────────────────────────

    async def _emit_delta_checkpoint(self, state: PlannerAgentSupervisorState) -> None:
        """Phase 17: DeltaCheckpoint 自动保存 —— 静默失败, 不影响主流程."""
        ctx = getattr(state, "ctx", None) or {}
        run_id = ctx.get("run_id")
        if not run_id:
            return
        try:
            settings = _get_settings()
            if not getattr(settings, "enable_delta_checkpoint", False):
                return
            from agentportcore.engine.infrastructure.checkpoint.delta_store import (
                DeltaCheckpointStore,
                NodeStatusChange,
                PostgresDeltaCheckpointStore,
                RunDelta,
            )
            iteration = getattr(state, "iteration", 0) or 0
            decision = getattr(state, "supervisor_decision", "CONTINUE") or "CONTINUE"
            changes: dict[str, NodeStatusChange] = {}
            plan = getattr(state, "final_plan", None) or getattr(state, "plan_result", None)
            for node in getattr(plan, "nodes", []) or []:
                nid = getattr(node, "node_id", None) or getattr(node, "id", None)
                nstatus = getattr(node, "status", None) or getattr(node, "state", None)
                if nid and nstatus:
                    changes[nid] = NodeStatusChange(
                        node_id=nid, old_status="", new_status=nstatus
                    )
            replan = decision == "REPLAN"
            # Phase 14: 查询最近 CircuitBreaker 熔断事件
            cb_event = None
            try:
                from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import (
                    FederationCircuitBreakerV2,
                )
                breaker = FederationCircuitBreakerV2.instance() if hasattr(FederationCircuitBreakerV2, "instance") else None
                if breaker is not None:
                    import threading
                    # 获取最近 60s 内有状态变化的熔断项
                    cb_event = {
                        k: {"state": v.state, "failure_count": v.failure_count, "opened_at": getattr(v, "opened_at", None)}
                        for k, v in breaker._states.items()
                        if getattr(v, "state", "CLOSED") != "CLOSED"
                    } or None
            except Exception:
                pass

            # Phase 15: 收集所有 node 的 execution_mode 快照
            execution_mode_snapshot = None
            try:
                ems = {}
                for node in getattr(plan, "nodes", []) or []:
                    nid = getattr(node, "node_id", None) or getattr(node, "id", None)
                    em = getattr(node, "execution_mode", None)
                    if nid and em is not None:
                        ems[nid] = em if isinstance(em, str) else (getattr(em, "mode", str(em)) or str(em))
                if ems:
                    execution_mode_snapshot = ems
            except Exception:
                pass

            delta = RunDelta(
                iteration=iteration,
                dag_node_status_changes=changes,
                supervisor_decision=decision,
                replan_patch_applied=replan,
                replan_strategy="supervisor_loop" if replan else None,
                elapsed_ms_at_snapshot=int((time.time() - getattr(state, "execution_started_at", time.time())) * 1000),
                circuit_breaker_event=cb_event,
                execution_mode_snapshot=execution_mode_snapshot,
            )
            await PostgresDeltaCheckpointStore.instance().save_delta(run_id, delta)
        except Exception:
            pass
    def _supervisor_state_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
        return {"error": None}

    def _emit_tiered_blackboard(self, state: PlannerAgentSupervisorState, exec_res: dict) -> None:
        """Phase 13: TieredBlackboard wave_private 自动写入 —— 同步、静默失败."""
        ctx = getattr(state, "ctx", None) or {}
        run_id = ctx.get("run_id")
        if not run_id:
            return
        try:
            settings = _get_settings()
            if not getattr(settings, "enable_tiered_blackboard", False):
                return
            from agentportcore.engine.domain.dynamic.services.tiered_blackboard import TieredBlackboardManager
            bb = TieredBlackboardManager.get(run_id)
            wave_idx = getattr(state, "current_wave_index", 0)
            bb.put("wave_index", wave_idx, tier="wave_private", wave_index=wave_idx)
            bb.put("iteration", getattr(state, "iteration", 0), tier="wave_private", wave_index=wave_idx)
            bb.put("wave_results", exec_res.get("wave_results", []), tier="wave_private", wave_index=wave_idx)
            bb.put("wave_failures", exec_res.get("wave_failures", []), tier="wave_private", wave_index=wave_idx)
            plan = getattr(state, "plan_result", None) or getattr(state, "final_plan", None)
            if plan is not None:
                bb.put("total_plan_nodes", len(getattr(plan, "nodes", []) or []), tier="shared")
                bb.put("plan_id", getattr(plan, "plan_id", ""), tier="shared")
        except Exception:
            pass


    async def _plan_node_supervisor(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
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
                    logger.info("PlannerAgent.Supervisor NativeLLMPlanner success, nodes=%d",
                                len(getattr(native_result, "nodes", []) or []))
                    return {"plan_result": native_result}
            except Exception as exc:
                logger.warning("PlannerAgent.Supervisor NativeLLMPlanner failed: %s", exc)

        if self._builder is not None:
            try:
                builder_result = await self._builder.build_with_modes_async({'user_query': state.query})
                logger.info("PlannerAgent.Supervisor DagPlanBuilderV2 fallback success")
                return {"plan_result": builder_result}
            except Exception as exc:
                logger.warning("PlannerAgent.Supervisor DagPlanBuilderV2 also failed: %s", exc)
                return {"error": str(exc), "plan_result": None}

        return {"error": "no planner backend available", "plan_result": None}

    async def _exec_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
        """执行当前 wave —— 委托给 DagExecutorV2 (Phase 11 execute_wave_step 集成)."""
        plan = state.plan_result or state.final_plan
        if plan is None:
            return {"wave_results": [], "wave_failures": [], "next_wave_index": state.current_wave_index}

        # Phase 23 B: CostBudgetAllocator Wave 级预算分配 —— 执行前分配预算, 超分配时降级
        wave_budget = self._emit_cost_budget_allocate(state, plan)

        try:
            from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import DagExecutorV2
            from agentportcore.engine.domain.dynamic.services.tiered_blackboard import TieredBlackboard

            # 确保 Blackboard 存在
            bb = state.blackboard
            if bb is None:
                bb = TieredBlackboard(run_id=str(uuid.uuid4()))
                state.blackboard = bb

            # 尝试使用 execute_wave_step (Phase 11 新增方法)
            executor = DagExecutorV2(blackboard=bb)
            if hasattr(executor, "execute_wave_step"):
                result = await executor.execute_wave_step(
                    dag_plan=plan,
                    wave_index=state.current_wave_index,
                    blackboard=bb,
                    ctx=state.ctx,
                )
                run_id = getattr(state, "run_id", None)
                if run_id and self._phase27_reflection_db is not None:
                    try:
                        node_results_serializable = []
                        for n in result.node_results:
                            node_results_serializable.append({
                                "node_id": getattr(n, "node_id", str(n)),
                                "status": getattr(n, "status", "unknown"),
                                "latency_ms": getattr(n, "latency_ms", 0.0),
                            })
                        await self._phase27_record_wave_execution(
                            run_id=str(run_id), wave_idx=state.current_wave_index,
                            iteration=state.iteration, node_results=node_results_serializable,
                        )
                    except Exception as exc:
                        logger.debug("Phase 27 wave_execution record skipped: %s", exc)
                return {
                    "wave_results": result.node_results,
                    "wave_failures": [f for f in result.node_results if getattr(f, "status", "") == "failed"],
                    "next_wave_index": state.current_wave_index + 1 if not result.completed else state.current_wave_index,
                }
            else:
                # Fallback: 手动提取 wave nodes 执行
                waves = getattr(plan, "waves", []) or []
                wave_nodes: list[Any] = []
                if waves and state.current_wave_index < len(waves):
                    node_map = getattr(plan, "node_map", {})
                    wave_nodes = [node_map.get(nid) for nid in waves[state.current_wave_index] if nid in node_map]
                if state.session is not None:
                    await executor.execute_wave(wave_nodes or [], session=state.session, context=state.ctx)
                # 更新节点状态
                failures = [n for n in wave_nodes if getattr(n, "status", "") == "failed"]
                run_id = getattr(state, "run_id", None)
                if run_id and self._phase27_reflection_db is not None:
                    try:
                        node_results_serializable = []
                        for n in wave_nodes:
                            node_results_serializable.append({
                                "node_id": getattr(n, "node_id", str(n)),
                                "status": getattr(n, "status", "unknown"),
                                "latency_ms": getattr(n, "latency_ms", 0.0),
                            })
                        await self._phase27_record_wave_execution(
                            run_id=str(run_id), wave_idx=state.current_wave_index,
                            iteration=state.iteration, node_results=node_results_serializable,
                        )
                    except Exception as exc:
                        logger.debug("Phase 27 wave_execution record (fallback) skipped: %s", exc)
                return {
                    "wave_results": wave_nodes,
                    "wave_failures": failures,
                    "next_wave_index": state.current_wave_index + 1,
                }
        except Exception as exc:
            logger.warning("PlannerAgent.Supervisor exec_node error: %s", exc)
            return {"wave_results": [], "wave_failures": [], "next_wave_index": state.current_wave_index, "error": str(exc)}

    async def _supervise_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
        """Phase 11: Supervisor 决策 —— 规则引擎 + LLM 可选增强."""
        settings = _get_settings()
        if settings is None:
            settings = type("S", (), {"supervisor_max_iterations": 8, "supervisor_max_replans_per_run": 5, "supervisor_llm_decision_enabled": False, "supervisor_timeout_ms": 1800000})()

        plan = state.plan_result or state.final_plan
        total_nodes = len(getattr(plan, "nodes", []) or []) if plan else 0
        completed_ids = {
            getattr(n, "node_id", "") for n in state.execution_results
            if getattr(n, "status", "") == "completed" or getattr(n, "status", "") == "success"
        }
        failed_ids = {
            getattr(n, "node_id", "") for n in state.execution_results
            if getattr(n, "status", "") == "failed"
        }
        completed_count = len(completed_ids)
        failed_count = len(failed_ids)
        remaining_count = max(total_nodes - completed_count - failed_count, 0)

        # Phase 11: LLM 决策增强 (supervisor_llm_decision_enabled 开关)
        if getattr(settings, "supervisor_llm_decision_enabled", False):
            llm_result = await self._supervise_via_llm(state, completed_count, failed_count, remaining_count, total_nodes)
            if llm_result and llm_result.get("supervisor_decision"):
                return llm_result

        # Phase 15: DynamicMode 调用
        if getattr(settings, "enable_dynamic_execution_mode", False):
            try:
                from agentportcore.engine.domain.dynamic.services.dynamic_execution_mode import (
                    DynamicExecutionModeClassifier,
                )
                classifier = DynamicExecutionModeClassifier.instance()
                if waves := getattr(plan, "waves", []) or []:
                    ni = state.current_wave_index
                    if 0 <= ni < len(waves) and hasattr(plan, "node_map"):
                        for nid in waves[ni]:
                            node = plan.node_map.get(nid)
                            if node is not None:
                                decision = await classifier.classify(
                                    node, blackboard=state.blackboard,
                                )
                                if decision.is_change:
                                    from agentportcore.engine.domain.entities.execution_mode import ExecutionMode
                                    try:
                                        node.execution_mode = ExecutionMode(decision.mode)
                                    except Exception:
                                        pass
            except Exception as exc:
                logger.debug("Supervisor DynamicMode skipped: %s", exc)

        # Hard limit checks (must abort regardless of LLM)
        if state.iteration >= settings.supervisor_max_iterations:
            return self._decision("ABORT", f"max_iterations={settings.supervisor_max_iterations} reached", None)
        if state.replan_count >= settings.supervisor_max_replans_per_run:
            return self._decision("ABORT", f"max_replans={settings.supervisor_max_replans_per_run} reached", None)

        # LLM Path (可选增强 —— 在规则引擎之前, 失败则回退规则)
        if getattr(settings, "supervisor_llm_decision_enabled", False):
            try:
                llm_res = await self._supervise_via_llm(state, completed_count, failed_count, remaining_count, total_nodes)
                if llm_res.get("supervisor_decision") != "CONTINUE" or llm_res.get("suggested_action"):
                    return llm_res
            except Exception as exc:
                logger.debug("Supervisor LLM fallback to rule: %s", exc)

        # Rule Engine fallback (fast path)
        if remaining_count == 0 and failed_count == 0 and total_nodes > 0:
            return self._decision("FINISH", "all nodes completed successfully", None)
        if failed_count > 0:
            return self._decision("REPLAN", f"{failed_count} node(s) failed, batch replan needed", None)
        if waves := getattr(plan, "waves", []) or []:
            if state.current_wave_index + 1 < len(waves):
                return self._decision("CONTINUE", f"next wave ready: wave_index={state.current_wave_index + 1}", None)
        return self._decision("FINISH", "all waves executed, no remaining nodes", None)

    def _decision(self, decision: str, rationale: str, suggested: str | None) -> dict[str, Any]:
        return {
            "supervisor_decision": decision,
            "supervisor_rationale": rationale,
            "suggested_action": suggested,
        }

    async def _supervise_via_llm(
        self, state: PlannerAgentSupervisorState,
        completed_count: int, failed_count: int, remaining_count: int, total_nodes: int,
    ) -> dict[str, Any]:
        _get_settings()
        llm = _try_supervisor_llm()
        if llm is None:
            return self._decision("CONTINUE", "llm unavailable, rule fallback", None)

        try:
            from agentportcore.engine.domain.dynamic.services.llm_native_planner_prompts import SUPERVISOR_PROMPT
            bb_summary = ""
            if state.blackboard is not None:
                try:
                    snap = state.blackboard.read_all() if hasattr(state.blackboard, "read_all") else {}
                    import json
                    bb_summary = json.dumps(dict(list(snap.items())[:20]), default=str, ensure_ascii=False)
                except Exception:
                    bb_summary = "<unavailable>"

            failed_summary = "\n".join(
                f"  - {getattr(n, 'node_id', '?')}: {getattr(n, 'error', '') or getattr(n, 'last_error', '') or 'unknown'}"
                for n in state.failed_nodes[:10]
            ) or "<none>"

            prompt = SUPERVISOR_PROMPT.format(
                user_query=state.query[:200],
                complexity_level=state.complexity_level,
                iteration=state.iteration,
                max_iterations=state.max_iterations,
                current_wave_index=state.current_wave_index,
                total_nodes=total_nodes,
                completed_count=completed_count,
                failed_count=failed_count,
                remaining_count=remaining_count,
                replan_count=state.replan_count,
                elapsed_ms=int((time.time() - state.execution_started_at) * 1000),
                blackboard_summary=bb_summary,
                failed_nodes_summary=failed_summary,
            )

            import json
            response = await llm.ainvoke(prompt)
            text = getattr(response, "content", str(response))
            # 尝试提取 JSON
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(text[start:end])
                decision = str(data.get("decision", "CONTINUE")).upper()
                if decision not in ("CONTINUE", "REPLAN", "ADAPT", "FINISH", "ABORT"):
                    decision = "CONTINUE"
                return self._decision(
                    decision,
                    str(data.get("rationale", "llm_decision")),
                    str(data.get("suggested_action", "")) or None,
                )
            return self._decision("CONTINUE", "llm response parse failed, rule fallback", None)
        except Exception as exc:
            logger.debug("Supervisor LLM exception: %s", exc)
            return self._decision("CONTINUE", f"llm exception: {exc}", None)

    def _emit_causal_graph_validate(self, state: PlannerAgentSupervisorState, plan_result: Any) -> bool:
        """Phase 16: CausalGraph 自动校验 DagPlan —— 返回 True 表示有无条件循环(需拦截)."""
        ctx = getattr(state, "ctx", None) or {}
        run_id = ctx.get("run_id")
        if not run_id or plan_result is None:
            return False
        try:
            settings = _get_settings()
            if not getattr(settings, "enable_causal_graph", False):
                return False
            graph = plan_result.to_causal_graph()
            warnings = graph.validate()
            if warnings:
                from agentportcore.engine.domain.dynamic.services.tiered_blackboard import TieredBlackboardManager
                bb = TieredBlackboardManager.get(run_id)
                bb.put("causal_graph_warnings", warnings, tier="shared")
                bb.put("causal_graph_has_warnings", True, tier="shared")
                return any("unconditional" in w for w in warnings)
        except Exception:
            pass
        return False


    async def _replan_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
        """Phase 11: Replan 节点 —— 委托 Phase 12 BatchReplanner."""
        settings = _get_settings()

        # 尝试 BatchReplanner (Phase 12)
        if self._batch_replanner is not None and getattr(settings, "enable_batch_replanner", False):
            try:
                from agentportcore.engine.domain.entities.supervisor import BatchReplanRequest, NodeFailure
                failures = state.failed_nodes[:]
                request = BatchReplanRequest(
                    dag_plan=state.plan_result or state.final_plan,
                    node_failures=[
                        NodeFailure(
                            node_id=getattr(f, "node_id", ""),
                            reason=getattr(f, "error", "") or getattr(f, "last_error", ""),
                            error_message=getattr(f, "error", "") or getattr(f, "last_error", ""),
                        )
                        for f in failures
                    ],
                    supervisor_hint=state.suggested_action or "",
                    iteration=state.iteration,
                )
                result = await self._batch_replanner.replan_batch(
                    request=request,
                    session=state.session,
                    blackboard=state.blackboard,
                    ctx=state.ctx,
                )
                # 应用 patch
                plan = state.plan_result or state.final_plan
                for patch in result.patches:
                    if patch is not None and plan is not None and hasattr(patch, "apply_to"):
                        plan = patch.apply_to(plan)
                        state.plan_result = plan
                        state.final_plan = plan
                logger.info("PlannerAgent.Supervisor BatchReplanner success: conflicts=%d", len(result.conflicts))
                return {"plan_result": plan, "replan_delta": 1}
            except Exception as exc:
                logger.warning("PlannerAgent.Supervisor BatchReplanner failed: %s, fallback retry", exc)

        # Fallback: 简单重试 (标记 failed 节点为 pending)
        plan = state.plan_result or state.final_plan
        if plan is not None and hasattr(plan, "node_map"):
            for n in state.failed_nodes:
                nid = getattr(n, "node_id", "")
                if nid in plan.node_map:
                    plan.node_map[nid].status = "pending"
                    plan.node_map[nid].error = ""
            state.plan_result = plan
            state.final_plan = plan
        return {"plan_result": plan, "replan_delta": 1}

    async def _finalize_node(self, state: PlannerAgentSupervisorState) -> dict[str, Any]:
        plan = state.plan_result or state.final_plan
        logger.info(
            "PlannerAgent.Supervisor finalize: iterations=%d replans=%d decision=%s elapsed_ms=%d",
            state.iteration, state.replan_count, state.supervisor_decision,
            state.execution_elapsed_ms,
        )
        blackboard = getattr(state, "blackboard", None)
        if blackboard is not None and hasattr(blackboard, "shared"):
            try:
                blackboard.shared.pop("__session__", None)
            except Exception:
                pass
        return {"final_plan": plan}

    def _supervisor_gate(self, state: PlannerAgentSupervisorState) -> str:
        """LangGraph conditional edge gate —— 从状态读取 Supervisor 决策."""
        return state.supervisor_decision or "CONTINUE"

    # ── Phase 6 原有节点 (保持不变, 向后兼容) ──────────────
    async def plan(
        self,
        query: str,
        *,
        complexity_level: str = "L2",
        conversation_history: list[dict[str, str]] | None = None,
        available_agents: list[str] | None = None,
        baseline_plan: dict[str, Any] | None = None,
    ) -> Any:
        """Phase 6 原有入口 —— SupervisorLoop 关闭时用."""
        state = PlannerAgentState(
            query=query,
            complexity_level=complexity_level,
            conversation_history=conversation_history or [],
            available_agents=available_agents or [],
            baseline_plan=baseline_plan,
        )

        if self._graph is not None and _gate_native_enabled() and _gate_complexity_pass(complexity_level):
            try:
                result = await self._graph.ainvoke(state)
                if getattr(result, "final_plan", None) is not None:
                    return result.final_plan
                if getattr(result, "plan_result", None) is not None:
                    return result.plan_result
            except Exception as exc:
                logger.warning("PlannerAgent LangGraph path failed, fallback: %s", exc)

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
                    return {"plan_result": native_result}
            except Exception as exc:
                logger.warning("PlannerAgent NativeLLMPlanner failed: %s", exc)
                if not self._fallback_allowed():
                    return {"error": str(exc), "plan_result": None}

        if self._builder is not None:
            try:
                builder_result = await self._builder.build_with_modes_async({'user_query': state.query})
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

    # ── Phase 19: PlanCompiler 集成 helper ────────────────────

    def _emit_plan_compiler_validate(self, state: Any, dag_plan: Any) -> bool:
        """Phase 19: PlanCompiler 四校验 —— strict_mode 不满足时返回 True (blocked)."""
        settings = _get_settings()
        if settings is None or not getattr(settings, "enable_plan_compiler", False):
            return False
        if dag_plan is None:
            return False

        try:
            from agentportcore.engine.domain.dynamic.services.plan_compiler import PlanCompiler
            compiler = PlanCompiler()
            strict = getattr(settings, "plan_compiler_strict_mode", False)
            result = compiler.compile(dag_plan, strict_mode=strict)

            report = getattr(result, "validation", None) or result
            validated = getattr(report, "validated", False)
            total_errors = getattr(report, "total_errors", 0)
            total_warnings = getattr(report, "total_warnings", 0)

            if total_warnings > 0:
                logger.info(
                    "PlanCompiler warnings: wave_compiled=%d, total_waves=%d, cost=%.6f",
                    getattr(result, "optimized_waves", 0),
                    getattr(result, "estimated_total_waves", 0),
                    getattr(result, "total_cost_usd", 0.0),
                )
            if not validated or total_errors > 0:
                logger.warning(
                    "PlanCompiler BLOCKED: validated=%s errors=%d warnings=%d",
                    validated, total_errors, total_warnings,
                )
                return True
            return False
        except Exception as exc:
            logger.debug("PlanCompiler validate skipped: %s", exc)
            return False

    # ── Phase 18: Self-Reflection 集成 helper ──────────────────

    async def _emit_self_reflection(self, state: Any, exec_res: dict) -> Any | None:
        """Phase 18: SelfReflectionService 双层反思 —— 返回 WaveReflection 或 None."""
        settings = _get_settings()
        if settings is None or not getattr(settings, "enable_reflection_loop", False):
            return None

        completed_ids = []
        for r in exec_res.get("wave_results", []) or []:
            if getattr(r, "status", "") in ("completed", "success"):
                completed_ids.append(getattr(r, "node_id", ""))
        failed_ids = []
        for r in exec_res.get("wave_failures", []) or []:
            failed_ids.append(getattr(r, "node_id", ""))

        try:
            from agentportcore.engine.domain.dynamic.services.self_reflection import (
                SelfReflectionService,
            )
            service = SelfReflectionService()

            meta_cog_score = 1.0
            try:
                from agentportcore.engine.domain.dynamic.services.meta_cognition import (
                    MetaCognitionService,
                )
                mc = MetaCognitionService.instance() if hasattr(MetaCognitionService, "instance") else MetaCognitionService()
                mc_result = mc.score(state.plan_result, exec_res.get("wave_results", []))
                meta_cog_score = getattr(mc_result, "overall_score", 1.0) if mc_result else 1.0
            except Exception as exc:
                logger.debug("SelfReflection meta_cognition fallback: %s", exc)

            reflection = await service.reflect(
                query=state.query,
                complexity_level=state.complexity_level,
                iteration=state.iteration,
                max_iterations=state.max_iterations,
                meta_cog_score=meta_cog_score,
                wave_index=state.current_wave_index,
                completed_nodes=completed_ids,
                failed_nodes=failed_ids,
                dag_plan=state.plan_result,
                replan_count=state.replan_count,
            )

            if reflection is None:
                return None

            ctx = getattr(state, "ctx", None) or {}
            if ctx.get("run_id"):
                service.inject_into_blackboard(reflection, state.blackboard)

            confidence_threshold = getattr(settings, "reflection_confidence_for_override", 0.7)
            if reflection.should_override_decision(confidence_threshold):
                return reflection
            return None
        except Exception as exc:
            logger.debug("SelfReflection emit skipped: %s", exc)
            return None

    # ── Phase 23 B: CostBudgetAllocator 集成 helper ────────────

    def _emit_cost_budget_allocate(self, state: Any, dag_plan: Any) -> Any | None:
        """Phase 23 B: CostBudgetAllocator Wave 级预算分配."""
        settings = _get_settings()
        if settings is None or not getattr(settings, "enable_cost_budget_allocator", False):
            return None

        try:
            from agentportcore.engine.domain.dynamic.services.chaos_and_cost import CostBudgetAllocator
            allocator = CostBudgetAllocator()
            waves = getattr(dag_plan, "waves", []) or []
            remaining = max(
                getattr(settings, "cost_budget_total_tokens", 50000) - sum(
                    getattr(state, "execution_elapsed_ms", 0) // 10, 0
                ),
                1000,
            )
            budgets = allocator.allocate(
                dag_plan,
                state.iteration,
                max(len(waves) - state.current_wave_index, 1),
                remaining,
            )
            if budgets:
                ctx = getattr(state, "ctx", None) or {}
                ctx["wave_budgets"] = budgets
                return budgets
            return None
        except Exception as exc:
            logger.debug("CostBudgetAllocator skipped: %s", exc)
            return None

    # ── Phase 23 C: PlanRegressionTest integration ────────────

    async def _emit_plan_regression_test(self, state: Any) -> None:
        """Phase 23 C: PlanRegressionTest —— 循环结束后对基线 run 做语义相似度对比.

        行为:
          1. 自动把当前 run 的 final_plan 注册到 baseline cache (self-register)
          2. 若 state.baseline_run_id 存在, 则做 baseline 对比
        """
        settings = _get_settings()
        if settings is None or not getattr(settings, "enable_plan_regression_test", False):
            return

        try:
            from agentportcore.engine.domain.dynamic.services.chaos_and_cost import PlanRegressionTest
            tester = PlanRegressionTest()

            # Step 1: 自注册当前 run 的 final_plan 为 baseline
            ctx = getattr(state, "ctx", None) or {}
            current_run_id = ctx.get("run_id") or getattr(state, "run_id", None)
            current_plan = state.final_plan or state.plan_result
            if current_run_id is not None and current_plan is not None:
                tester.register_baseline(current_run_id, current_plan)

            run_id = current_run_id
            baseline_run_id = getattr(state, "baseline_run_id", None)
            if baseline_run_id is None:
                return

            result = await tester.compare(
                baseline_run_id=baseline_run_id,
                new_planner_config=None,
            )
            if result is not None:
                passed = getattr(result, "passed", True)
                plan_diff = getattr(result, "plan_diff", None)
                is_regression = getattr(plan_diff, "is_regression", False) if plan_diff else False
                final_sim = getattr(plan_diff, "final_output_similarity", 1.0) if plan_diff else 1.0

                logger.info(
                    "PlanRegressionTest: baseline=%s run=%s passed=%s similarity=%.3f regression=%s",
                    baseline_run_id, run_id, passed, final_sim, is_regression,
                )
                await self._emit_event(ctx, "plan_regression_result", {
                    "run_id": run_id,
                    "baseline_run_id": baseline_run_id,
                    "passed": passed,
                    "similarity": final_sim,
                    "is_regression": is_regression,
                })
        except Exception as exc:
            logger.debug("PlanRegressionTest skipped: %s", exc)