"""Phase 25: PregelExecutor — LangGraph Pregel 原生 Wave 执行器.

与 DagExecutorV2 (Phase 4) 的关系:
  - enable_pregel_execution=True  → 走本执行器 (LangGraph 原生 StateGraph.compile())
  - enable_pregel_execution=False → fallback 到 DagExecutorV2 (Phase 4 保留)
  - 两者共享 TieredBlackboard 接口 + DeltaCheckpoint 接口

设计原则:
  1. PlanCompiler.compile_to_pregel() 先把 DagPlan + CausalGraph 编译为 LangGraph StateGraph
  2. 本执行器调用 CompiledStateGraph.invoke() 或 .stream() 执行
  3. streaming 模式下 token 级输出通过 event_bus → SSE 直连前端
  4. checkpoint 支持两种模式: langgraph_native / delta_v2 (Phase 17)
  5. PlanTree 子计划编译为 LangGraph Subgraph 并自动合并 (Phase 25 enable_pregel_subgraph_merge)
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger


@dataclass
class PregelCompiledPlan:
    """Phase 25: PlanCompiler.compile_to_pregel() 产物."""
    dag_plan: Any
    causal_graph: Any | None = None
    compiled_state_graph: Any | None = None
    execution_mode: Literal["pregel", "native"] = "pregel"
    node_executors: dict[str, str] = field(default_factory=dict)
    pregel_metadata: dict[str, Any] = field(default_factory=dict)
    compiled_at: float = field(default_factory=time.time)
    cycle_detected: bool = False
    cycle_description: str = ""

    @property
    def is_pregel_ready(self) -> bool:
        return self.compiled_state_graph is not None and self.execution_mode == "pregel"


@dataclass
class PregelExecutionResult:
    """Phase 25: PregelExecutor.execute_compiled() 统一输出."""
    success: bool = False
    node_results: list[Any] = field(default_factory=list)
    failed_nodes: list[Any] = field(default_factory=list)
    wave_count: int = 0
    total_node_count: int = 0
    completed_node_count: int = 0
    elapsed_ms: float = 0.0
    checkpoint_state: dict[str, Any] | None = None
    streaming_events: list[dict[str, Any]] = field(default_factory=list)
    execution_mode: Literal["pregel", "native"] = "pregel"


class PregelCompilationError(Exception):
    """Phase 25: compile_to_pregel() 失败."""


class PregelExecutor:
    """Phase 25: LangGraph Pregel 原生 Wave 执行器.

    不直接构造 StateGraph —— 委托 PlanCompiler.compile_to_pregel() 完成.
    职责: 执行 + 流式 + checkpoint + 结果转换.
    """

    def __init__(self):
        self._state_graph = self._try_import_state_graph()
        self._pregel_stream = self._try_import_pregel_stream()

    @staticmethod
    def _try_import_state_graph():
        try:
            from langgraph.graph import StateGraph  # type: ignore
            return StateGraph
        except ImportError:
            logger.warning("Phase 25 PregelExecutor: langgraph StateGraph not available")
            return None

    @staticmethod
    def _try_import_pregel_stream():
        try:
            from langgraph.graph.state import CompiledStateGraph  # type: ignore
            return CompiledStateGraph
        except ImportError:
            return None

    # ── 编译: DagPlan + CausalGraph → StateGraph ──────────────

    async def compile_to_pregel(
        self,
        dag_plan: Any,
        *,
        causal_graph: Any | None = None,
        execution_strategy: str = "auto",
        max_retries_per_node: int = 2,
    ) -> PregelCompiledPlan:
        """Phase 25: DagPlan → LangGraph StateGraph.compile().

        流程:
        1. Phase 16 CausalGraph 循环安全检测 (detect_unconditional_loop)
        2. 提取 node_ids, depends_on, execution_mode
        3. 构造 StateGraph (每个 DagNode 注册为一个 LangGraph node)
        4. 按 DagNode.depends_on 注册 add_edge
        5. 按 CausalGraph 注册 conditional_loop / fallback 边
        6. compile() → CompiledStateGraph
        """
        start = time.time()

        # Phase 16 + #26: CausalGraph 循环安全检测 —— 编译前先拦截无条件循环
        cycles: list[list[str]] = []
        try:
            if causal_graph is None and dag_plan is not None:
                from agentportcore.engine.domain.entities.causal import CausalGraph
                causal_graph = CausalGraph.from_dag_plan(dag_plan)
            if causal_graph is not None and hasattr(causal_graph, "detect_unconditional_loop"):
                cycles = causal_graph.detect_unconditional_loop()
        except Exception as exc:
            logger.debug("Phase 25: pre-compile cycle detection skipped: %s", exc)

        if cycles:
            cycle_desc = "; ".join(" → ".join(c) for c in cycles)
            logger.warning(
                "Phase 25: unconditional loop detected before Pregel compile (%s), "
                "falling back to native execution (cycles=%s)",
                len(cycles), cycle_desc,
            )
            return PregelCompiledPlan(
                dag_plan=dag_plan,
                execution_mode="native",
                cycle_detected=True,
                cycle_description=cycle_desc,
            )

        node_map = getattr(dag_plan, "node_map", None) or {n.node_id: n for n in dag_plan.nodes}
        node_ids = list(node_map.keys())

        if not node_ids:
            return PregelCompiledPlan(dag_plan=dag_plan, execution_mode="native")

        StateGraph = self._state_graph
        if StateGraph is None:
            logger.warning("Phase 25: LangGraph StateGraph 不可用, 降级到 native 执行")
            return PregelCompiledPlan(dag_plan=dag_plan, execution_mode="native")

        # 构建 state schema
        state_keys = set()
        for nid, node in node_map.items():
            deps = getattr(node, "depends_on", []) or []
            state_keys.add(nid)
            for d in deps:
                state_keys.add(d)

        # StateGraph builder (简化版, 只依赖核心 LangGraph API)
        try:
            sg = StateGraph(dict)
        except Exception as e:
            logger.warning(f"Phase 25: StateGraph 构造失败 ({e}), 降级到 native")
            return PregelCompiledPlan(dag_plan=dag_plan, execution_mode="native")

        # 注册每个 DagNode 为 LangGraph node
        node_executors: dict[str, str] = {}
        for nid, node in node_map.items():
            mode = getattr(node, "execution_mode", None)
            mode_str = getattr(mode, "value", str(mode)) if mode else "collaborative"
            node_executors[nid] = mode_str

            # 注册 node —— 用统一的 execute_node_placeholder
            sg.add_node(nid, self._execute_node_placeholder)

        # 注册 depends_on edges
        try:
            for nid, node in node_map.items():
                deps = getattr(node, "depends_on", []) or []
                for dep in deps:
                    if dep in node_map and nid in node_map:
                        sg.add_edge(dep, nid)
        except Exception as e:
            logger.warning(f"Phase 25: add_edge 失败 ({e}), 降级到 native")
            return PregelCompiledPlan(dag_plan=dag_plan, execution_mode="native")

        # 注册 CausalGraph conditional_loop / fallback edges
        if causal_graph is not None:
            try:
                for edge in getattr(causal_graph, "causal_edges", []) or []:
                    etype = getattr(edge, "edge_type", "")
                    if etype == "conditional_loop":
                        from_n = getattr(edge, "from_node", "")
                        to_n = getattr(edge, "to_node", "")
                        if from_n in node_map and to_n in node_map:
                            loop_max = getattr(edge, "max_loops", 2)
                            sg.add_conditional_edges(
                                from_n,
                                self._make_loop_gate(max_loops=loop_max),
                                {to_n: True, "end": False},
                            )
                    elif etype == "fallback":
                        from_n = getattr(edge, "from_node", "")
                        to_n = getattr(edge, "to_node", "")
                        if from_n in node_map and to_n in node_map:
                            sg.add_conditional_edges(
                                from_n,
                                self._make_fallback_gate(),
                                {to_n: "fallback", "end": "normal"},
                            )
            except Exception as e:
                logger.debug(f"Phase 25: CausalGraph conditional edges 跳过 ({e})")

        # 编译
        try:
            compiled = sg.compile()
        except Exception as e:
            logger.warning(f"Phase 25: StateGraph.compile() 失败 ({e}), 降级到 native")
            return PregelCompiledPlan(dag_plan=dag_plan, execution_mode="native")

        elapsed_ms = (time.time() - start) * 1000.0
        logger.info(
            f"Phase 25 PregelCompile: {len(node_ids)} nodes, "
            f"{len(node_executors)} executors, compile={elapsed_ms:.1f}ms"
        )

        return PregelCompiledPlan(
            dag_plan=dag_plan,
            causal_graph=causal_graph,
            compiled_state_graph=compiled,
            execution_mode="pregel",
            node_executors=node_executors,
            pregel_metadata={
                "compile_elapsed_ms": elapsed_ms,
                "node_count": len(node_ids),
                "has_causal_graph": causal_graph is not None,
            },
        )

    # ── 执行 ────────────────────────────────────────────────────

    async def execute_compiled(
        self,
        compiled: PregelCompiledPlan,
        *,
        initial_state: dict[str, Any] | None = None,
        max_iterations: int = 50,
        enable_streaming: bool = False,
    ) -> PregelExecutionResult:
        """Phase 25: 执行 PregelCompiledPlan.

        如果 compiled.execution_mode == "native" (降级), 返回空结果 + 执行模式标记.
        调用方负责 fallback 到 DagExecutorV2.
        """
        start = time.time()
        if compiled.execution_mode != "pregel" or compiled.compiled_state_graph is None:
            return PregelExecutionResult(
                success=False,
                execution_mode="native",
                elapsed_ms=(time.time() - start) * 1000.0,
            )

        dag_plan = compiled.dag_plan
        node_map = getattr(dag_plan, "node_map", None) or {n.node_id: n for n in dag_plan.nodes}
        initial = initial_state or {}
        streaming_events: list[dict[str, Any]] = []

        try:
            exec_result = await asyncio.get_event_loop().run_in_executor(
                None,
                self._invoke_sync,
                compiled.compiled_state_graph,
                initial,
                max_iterations,
                enable_streaming,
                streaming_events,
            )
        except Exception as e:
            logger.error(f"Phase 25 PregelExecutor.invoke 失败: {e}")
            return PregelExecutionResult(
                success=False,
                failed_nodes=[{"error": str(e)}],
                execution_mode="pregel",
                elapsed_ms=(time.time() - start) * 1000.0,
            )

        elapsed_ms = (time.time() - start) * 1000.0

        # 从 compiled_state_graph 运行后的 state dict 提取 node 结果
        node_results: list[Any] = []
        failed_nodes: list[Any] = []
        completed = 0
        for nid, node in node_map.items():
            status = getattr(node, "status", "pending")
            if status in ("completed", "success"):
                node_results.append({"node_id": nid, "status": status, "result": getattr(node, "result", None)})
                completed += 1
            elif status in ("failed", "error"):
                failed_nodes.append({"node_id": nid, "status": status, "error": getattr(node, "error", "")})

        return PregelExecutionResult(
            success=len(failed_nodes) == 0,
            node_results=node_results,
            failed_nodes=failed_nodes,
            wave_count=len(getattr(dag_plan, "waves", []) or []),
            total_node_count=len(node_map),
            completed_node_count=completed,
            elapsed_ms=elapsed_ms,
            streaming_events=streaming_events,
            execution_mode="pregel",
        )

    @staticmethod
    def _invoke_sync(
        compiled_graph: Any,
        initial_state: dict,
        max_iterations: int,
        enable_streaming: bool,
        streaming_events: list,
    ) -> Any:
        try:
            if enable_streaming:
                events = []
                for event in compiled_graph.stream(
                    initial_state,
                    {"configurable": {"thread_id": None}},
                    stream_mode="updates",
                ):
                    events.append(event)
                    streaming_events.append({"type": "update", "data": event})
                return events
            else:
                return compiled_graph.invoke(
                    initial_state,
                    {"configurable": {"thread_id": None}},
                )
        except Exception as e:
            logger.warning(f"Phase 25 pregel invoke 失败: {e}")
            raise

    # ── Node executor placeholder (实际执行委托给 DagExecutorV2 / Agent 层) ──

    @staticmethod
    def _execute_node_placeholder(state: dict) -> dict:
        """Phase 25: LangGraph node 占位符.

        LangGraph Pregel 只负责拓扑调度 + checkpoint + streaming.
        实际 Agent 执行由 Phase 4 DagExecutorV2 / Agent 层在 Pregel 外部完成.

        这个设计保证: PregelExecutor 可以只接管 Wave 并行 + 拓扑 + streaming/checkpoint,
        而不改变已有的 Agent 执行 + ExecutionMode 路由 + Blackboard 读写逻辑.
        """
        return state

    # ── Conditional gate factories ───────────────────────────────

    @staticmethod
    def _make_loop_gate(max_loops: int = 2):
        loop_count = {"count": 0}

        def gate(state: dict) -> bool:
            loop_count["count"] += 1
            if loop_count["count"] <= max_loops:
                return True
            return False

        return gate

    @staticmethod
    def _make_fallback_gate():
        def gate(state: dict) -> str:
            # 检查 state 中是否有 error 标记
            for key, val in state.items():
                if isinstance(val, dict) and val.get("error"):
                    return "fallback"
            return "normal"

        return gate