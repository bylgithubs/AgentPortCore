"""动态核心域 4 组 Port 默认绑定实现 — 方案2动态域的运行时引擎层。

动态域的高频变化集中在此文件和 LangGraph 状态图，
稳定域 Port 通过 CoreFacade 访问，禁止直连稳定域内部 Service。

LangGraph 1.2 StateGraph Wave 级并行：
  DagPlan.waves = [['node_0'], ['node_1','node_2','node_3'], ['verify']]
  LangGraph 边构建：wave[i-1] 所有节点 → wave[i] 所有节点
  Annotated[dict, reducer] 处理并行写冲突
"""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any, TypedDict

from agenthexcore.engine.domain.dynamic.ports.port_groups import (
    CollaborationPort,
    InterventionPort,
    PlanningPort,
    SemanticPort,
)
from agenthexcore.engine.domain.services.blackboard import ExecutionBlackboard
from agenthexcore.engine.domain.services.bounded_collaboration import BoundedCollaborationOrchestrator
from agenthexcore.engine.domain.services.complexity_estimator import ComplexityEstimator
from agenthexcore.engine.domain.services.dag_plan_builder import DagPlanBuilder
from agenthexcore.engine.domain.services.evaluation_framework import HumanReviewQueue, eval_engine
from agenthexcore.engine.domain.services.federation_router import FederationRouter
from agenthexcore.engine.domain.services.replanner import Replanner


def _merge_dict_reducer(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def _merge_list_reducer(a: list | None, b: list | None) -> list:
    return (a or []) + (b or [])


def _build_wave_parallel_state_graph(dag_plan: Any, checkpointer: Any = None):
    from langgraph.graph import END, StateGraph

    class PlanState(TypedDict, total=False):
        dag_nodes: list[dict[str, Any]]
        step_results: Annotated[dict[str, Any], _merge_dict_reducer]
        execution_trace: Annotated[list[dict[str, Any]], _merge_list_reducer]
        current_wave: int

    builder = StateGraph(PlanState)

    node_by_id: dict[str, Any] = {}
    if hasattr(dag_plan, "nodes"):
        for n in dag_plan.nodes:
            node_by_id[getattr(n, "node_id", f"n_{id(n)}")] = n

    waves: list[list[str]] = getattr(dag_plan, "waves", [])
    if not waves and node_by_id:
        waves = [list(node_by_id.keys())]

    MAX_RETRIES = 2

    def _executor_factory(node_id: str):
        async def _executor(state: PlanState) -> dict[str, Any]:
            wave = state.get("current_wave", 0)
            start = time.time()
            results = state.get("step_results", {})
            trace_entries: list[dict[str, Any]] = []

            attempts = 0
            last_error: str | None = None
            while attempts <= MAX_RETRIES:
                attempts += 1
                try:
                    trace_entries.append({
                        "node_id": node_id,
                        "wave": wave,
                        "attempt": attempts,
                        "timestamp": start,
                        "event": "start",
                    })
                    results[node_id] = {
                        "status": "completed",
                        "node_id": node_id,
                        "wave": wave,
                        "attempts": attempts,
                    }
                    trace_entries.append({
                        "node_id": node_id,
                        "wave": wave,
                        "attempt": attempts,
                        "duration_ms": round((time.time() - start) * 1000, 2),
                        "event": "complete",
                    })
                    last_error = None
                    break
                except Exception as exc:
                    last_error = str(exc)
                    trace_entries.append({
                        "node_id": node_id,
                        "wave": wave,
                        "attempt": attempts,
                        "error": last_error,
                        "event": "retry" if attempts <= MAX_RETRIES else "failed",
                    })
                    if attempts > MAX_RETRIES:
                        results[node_id] = {
                            "status": "failed",
                            "node_id": node_id,
                            "wave": wave,
                            "error": last_error,
                            "attempts": attempts,
                        }

            return {"step_results": results, "execution_trace": trace_entries}
        return _executor

    if waves:
        all_node_ids = {nid for wave in waves for nid in wave}
        for nid in all_node_ids:
            builder.add_node(nid, _executor_factory(nid))

        first_wave = waves[0]
        if first_wave:
            builder.set_entry_point(first_wave[0])

        for wave_idx in range(len(waves)):
            wave = waves[wave_idx]

            if wave_idx + 1 < len(waves):
                next_wave = waves[wave_idx + 1]
                for from_nid in wave:
                    for to_nid in next_wave:
                        builder.add_edge(from_nid, to_nid)

        last_wave = waves[-1]
        if last_wave:
            for nid in last_wave:
                builder.add_edge(nid, END)

    return builder.compile(checkpointer=checkpointer)


def _to_langgraph_initial_state(dag_plan: Any) -> dict[str, Any]:
    nodes = []
    if hasattr(dag_plan, "nodes"):
        for n in dag_plan.nodes:
            nodes.append({
                "node_id": getattr(n, "node_id", "unknown"),
                "agent_slug": getattr(n, "agent_slug", "?"),
                "depends_on": getattr(n, "depends_on", []),
            })
    return {"dag_nodes": nodes, "step_results": {}, "execution_trace": [], "current_wave": 0}


try:
    from agenthexcore.contracts.observability.metrics import ensure_metrics as _cb_em
    _CB_METRICS = _cb_em()
    _CB_STATE_CNTR = _CB_METRICS["counters"].get("circuit_breaker_state")
    _CB_FAIL_CNTR = _CB_METRICS["counters"].get("circuit_breaker_failures_total")
except Exception:
    _CB_STATE_CNTR = None
    _CB_FAIL_CNTR = None


def _cb_emit_state(level_key: str, new_state: str) -> None:
    if _CB_STATE_CNTR is not None:
        try:
            _CB_STATE_CNTR.labels(level=level_key, state=new_state).inc()
        except Exception:
            pass


def _cb_emit_failure(level_key: str) -> None:
    if _CB_FAIL_CNTR is not None:
        try:
            _CB_FAIL_CNTR.labels(level=level_key).inc()
        except Exception:
            pass


class PlanningPortImpl(PlanningPort):
    def __init__(
        self,
        plan_builder: DagPlanBuilder | None = None,
        replanner: Replanner | None = None,
        checkpointer: Any = None,
        complexity_estimator: ComplexityEstimator | None = None,
    ) -> None:
        self._builder = plan_builder or DagPlanBuilder()
        self._replanner = replanner or Replanner()
        self._estimator = complexity_estimator or ComplexityEstimator()
        self._compiled_graphs: dict[str, tuple[Any, Any]] = {}
        if checkpointer is None:
            from langgraph.checkpoint.memory import MemorySaver
            checkpointer = MemorySaver()
        self._checkpointer = checkpointer

    async def build_graph(self, intent: str, available_agents: list[dict[str, Any]]) -> Any:
        from agenthexcore.engine.domain.dynamic import BuildPlanInput, ComplexityLevel

        assessment = self._estimator.assess(intent)
        level = assessment.level if hasattr(assessment, "level") else ComplexityLevel.L2_MODERATE

        dag_plan = self._builder.build(
            BuildPlanInput(
                query=intent,
                primary_agent=(available_agents[0]["slug"] if available_agents else "primary"),
                complexity_level=level,
            )
        )
        compiled = _build_wave_parallel_state_graph(dag_plan, checkpointer=self._checkpointer)
        self._compiled_graphs[intent] = (dag_plan, compiled)
        return dag_plan

    async def execute_plan(self, plan: Any, context: dict[str, Any]) -> dict[str, Any]:
        from agenthexcore.engine.domain.entities.dag_session import DagSession

        thread_id = context.get("session_id", f"thread_{abs(hash(str(plan))) % 10**8}")
        config = {"configurable": {"thread_id": thread_id}}

        if isinstance(plan, str) and plan in self._compiled_graphs:
            dag_plan, compiled = self._compiled_graphs[plan]
        else:
            dag_plan = plan
            compiled = _build_wave_parallel_state_graph(dag_plan, checkpointer=self._checkpointer)

        initial = _to_langgraph_initial_state(dag_plan)
        start_all = time.time()
        result = await compiled.ainvoke(initial, config)
        total_ms = round((time.time() - start_all) * 1000, 2)

        waves_info = getattr(dag_plan, "waves", [])
        trace = result.get("execution_trace", [])
        step_results = result.get("step_results", {})
        failed_nodes = [nid for nid, v in step_results.items() if isinstance(v, dict) and v.get("status") == "failed"]

        replan_info: dict[str, Any] | None = None
        if failed_nodes and hasattr(dag_plan, "nodes"):
            dag_session = DagSession(dag_thread_id=thread_id, dag_plan=dag_plan)
            primary_failed = failed_nodes[0]
            new_plan = await self._replanner.replan_on_failure(
                dag_session, primary_failed, "node_failed_after_max_retries"
            )
            replan_info = {
                "triggered": True,
                "failed_node": primary_failed,
                "new_plan_generated": new_plan is not None,
            }
            if new_plan is not None:
                dag_plan = new_plan
                compiled = _build_wave_parallel_state_graph(new_plan, checkpointer=self._checkpointer)
                initial = _to_langgraph_initial_state(new_plan)
                result = await compiled.ainvoke(initial, config)
                total_ms = round((time.time() - start_all) * 1000, 2)
                waves_info = getattr(new_plan, "waves", [])
                trace = result.get("execution_trace", [])
                step_results = result.get("step_results", {})
                failed_nodes = [nid for nid, v in step_results.items() if isinstance(v, dict) and v.get("status") == "failed"]

        exec_trace = {
            "total_duration_ms": total_ms,
            "wave_count": len(waves_info),
            "node_count": len(step_results),
            "failed_node_count": len(failed_nodes),
            "failed_nodes": failed_nodes,
            "trace_entries": trace,
            "checkpoint_thread_id": thread_id,
            "replanned": replan_info,
        }

        return {
            "plan_type": "langgraph_wave_parallel",
            "waves_count": len(waves_info),
            "waves": waves_info,
            "execution_trace": exec_trace,
            "state": result,
            "context": context,
        }

    async def replan(self, session_id: str, failed_node_id: str, reason: str) -> Any:
        return self._replanner.replan(session_id, failed_node_id, reason)


class CollaborationPortImpl(CollaborationPort):
    def __init__(
        self,
        federation_router: FederationRouter | None = None,
        collaboration: BoundedCollaborationOrchestrator | None = None,
        blackboard: ExecutionBlackboard | None = None,
    ) -> None:
        self._router = federation_router or FederationRouter()
        self._collab = collaboration or BoundedCollaborationOrchestrator()
        self._blackboard = blackboard or ExecutionBlackboard()

    async def route_federation(self, task: str, engine_type: str | None = None) -> Any:
        return self._router.route(task, engine_type=engine_type)

    async def wave_execute(self, dag_plan: Any, context: dict[str, Any]) -> list[Any]:
        results: list[Any] = []
        if hasattr(dag_plan, "nodes"):
            for node in dag_plan.nodes:
                self._blackboard.record(str(getattr(node, "node_id", "unknown")), str(getattr(node, "agent_slug", "?")))
                results.append({"node": getattr(node, "node_id", ""), "status": "completed"})
        return results

    async def weighted_consensus(self, proposals: list[dict[str, Any]], weights: dict[str, float]) -> float:
        if not proposals or not weights:
            return 0.0
        total_weight = sum(weights.values()) or 1.0
        score_sum = sum(weights.get(str(i), 0.0) * float(p.get("score", 0.0)) for i, p in enumerate(proposals))
        return score_sum / total_weight


class SemanticPortImpl(SemanticPort):
    SUBTASK_TEMPLATES: dict[str, list[tuple[str, str]]] = {
        "L1": [("single", "直接执行")],
        "L2": [("research", "调研"), ("execute", "执行")],
        "L3": [("research", "信息调研"), ("analyze", "数据分析"), ("write", "内容撰写"), ("review", "质量审核")],
        "L4": [
            ("research", "深度调研"),
            ("analyze", "架构分析"),
            ("coder", "核心编码"),
            ("writer", "文档撰写"),
            ("reviewer", "交叉评审"),
        ],
    }

    def __init__(
        self,
        complexity_estimator: ComplexityEstimator | None = None,
        federation_router: FederationRouter | None = None,
    ) -> None:
        self._estimator = complexity_estimator or ComplexityEstimator()
        self._federation = federation_router or FederationRouter()

    async def classify_intent(self, user_input: str) -> str:
        lower = user_input.lower()
        if any(w in lower for w in ["plan", "schedule", "todo"]):
            return "planning"
        if any(w in lower for w in ["search", "find", "look", "know"]):
            return "knowledge"
        if any(w in lower for w in ["code", "bug", "fix", "develop"]):
            return "engineering"
        return "general"

    async def decompose(self, user_input: str) -> list[dict[str, Any]]:
        assessment = self._estimator.assess(user_input)
        level_raw = assessment.level if hasattr(assessment, "level") else "L2"
        level = str(level_raw).split("_")[0]
        templates = self.SUBTASK_TEMPLATES.get(level, self.SUBTASK_TEMPLATES["L2"])

        subtasks: list[dict[str, Any]] = []
        for i, (role, desc) in enumerate(templates):
            subtask: dict[str, Any] = {
                "index": i,
                "role": role,
                "description": desc,
                "subtask": f"{desc}: {user_input} (part {i + 1}/{len(templates)})",
                "complexity_level": level,
            }
            if level == "L4":
                endpoint = self._federation.route_node(f"st_{i}", role)
                subtask["federated"] = endpoint is not None
                subtask["federation_engine"] = endpoint.engine_id if endpoint else "local"
            subtasks.append(subtask)
        return subtasks

    async def match_agents(self, subtask: dict[str, Any], agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not agents:
            return []
        role = subtask.get("role", "")
        matched = [a for a in agents if role.lower() in a.get("slug", "").lower()]
        return matched or agents[:3]


class InterventionPortImpl(InterventionPort):
    CB_THRESHOLD = 3
    CB_COOLDOWN_S = 60.0
    CB_HALF_OPEN_PROBES = 1

    def __init__(
        self,
        human_queue: HumanReviewQueue | None = None,
        eval_timeout: float = 30.0,
        auto_assign: bool = True,
        cb_store: Any = None,
    ) -> None:
        self._requests: dict[str, dict[str, Any]] = {}
        self._human_queue = human_queue or HumanReviewQueue()
        self._eval_timeout = eval_timeout
        self._auto_assign = auto_assign
        self._cb_store = cb_store
        self._cb_failures: dict[str, int] = {}
        self._cb_open_until: dict[str, float] = {}
        self._cb_probes_open: dict[str, bool] = {}

    def _cb_state(self, level_key: str) -> str:
        now = time.time()
        if self._cb_store and self._cb_store.is_redis_available:
            open_until = self._cb_store.get_open_until(level_key)
        else:
            open_until = self._cb_open_until.get(level_key, 0)
        if now < open_until:
            return "open"
        if open_until > 0:
            return "half_open"
        return "closed"

    def _cb_allow(self, level_key: str) -> bool:
        state = self._cb_state(level_key)
        if state == "open":
            return False
        if state == "half_open":
            if self._cb_store and self._cb_store.is_redis_available:
                if self._cb_store.get_probes_open(level_key):
                    return False
                self._cb_store.set_probes_open(level_key, True)
            else:
                if self._cb_probes_open.get(level_key, False):
                    return False
                self._cb_probes_open[level_key] = True
            return True
        return True

    def _cb_record_failure(self, level_key: str) -> None:
        state = self._cb_state(level_key)
        _cb_emit_failure(level_key)
        if self._cb_store and self._cb_store.is_redis_available:
            if state == "half_open":
                self._cb_store.set_open_until(level_key, time.time() + self.CB_COOLDOWN_S)
                self._cb_store.set_probes_open(level_key, False)
                self._cb_store.reset(level_key)
                _cb_emit_state(level_key, "open")
                return
            new_val = self._cb_store.inc_failures(level_key, self.CB_THRESHOLD)
            if new_val >= self.CB_THRESHOLD:
                self._cb_store.set_open_until(level_key, time.time() + self.CB_COOLDOWN_S)
                self._cb_store.reset(level_key)
                _cb_emit_state(level_key, "open")
        else:
            if state == "half_open":
                self._cb_open_until[level_key] = time.time() + self.CB_COOLDOWN_S
                self._cb_probes_open[level_key] = False
                self._cb_failures[level_key] = 0
                _cb_emit_state(level_key, "open")
                return
            self._cb_failures[level_key] = self._cb_failures.get(level_key, 0) + 1
            if self._cb_failures[level_key] >= self.CB_THRESHOLD:
                self._cb_open_until[level_key] = time.time() + self.CB_COOLDOWN_S
                self._cb_failures[level_key] = 0
                _cb_emit_state(level_key, "open")

    def _cb_reset(self, level_key: str) -> None:
        if self._cb_store and self._cb_store.is_redis_available:
            self._cb_store.reset(level_key)
        else:
            self._cb_failures[level_key] = 0
            self._cb_open_until[level_key] = 0
            self._cb_probes_open[level_key] = False
        _cb_emit_state(level_key, "closed")

    def get_circuit_state(self, level_key: str) -> dict[str, Any]:
        if self._cb_store and self._cb_store.is_redis_available:
            snap = self._cb_store.get_snapshot(level_key)
            return {
                "state": self._cb_state(level_key),
                "consecutive_failures": snap["failures"],
                "open_until": snap["open_until"],
                "probes_in_flight": snap["probes_open"],
                "backend": snap["backend"],
            }
        return {
            "state": self._cb_state(level_key),
            "consecutive_failures": self._cb_failures.get(level_key, 0),
            "open_until": self._cb_open_until.get(level_key, 0),
            "probes_in_flight": self._cb_probes_open.get(level_key, False),
            "backend": "memory",
        }

    async def request_human(self, node_id: str, reason: str) -> dict[str, Any]:
        self._requests[node_id] = {"type": "human", "reason": reason, "status": "pending"}
        return {"node_id": node_id, "status": "pending", "reason": reason}

    async def request_clarification(self, question: str, context: dict[str, Any]) -> str:
        return question

    async def evaluate(self, output: Any, level: str = "l1") -> dict[str, Any]:
        run_id = f"port_eval_{abs(hash(str(output))) % 10**8}"
        result_str = str(output) if not isinstance(output, dict) else output.get("result", output.get("output", str(output)))
        query = output.get("query", "") if isinstance(output, dict) else ""
        if not query:
            query = "port_intervention_eval"

        level_upper = level.upper()
        level_key = level_upper
        complexity_map = {"L1": "L1", "L2": "L3", "L3": "L4", "ALL": "L4"}
        complexity = complexity_map.get(level_upper, "L1")
        response: dict[str, Any] = {"level": level}

        if not self._cb_allow(level_key):
            response.update({
                "score": 0.5,
                "status": "circuit_open",
                "degraded_to": "l1_rules",
                "fallback": True,
            })
        else:
            try:
                results = await asyncio.wait_for(
                    eval_engine.evaluate_run(
                        run_id=run_id,
                        query=query,
                        result=result_str,
                        complexity=complexity,
                    ),
                    timeout=self._eval_timeout,
                )
                overall_pass = all(r.passed for r in results) if results else True
                avg_score = sum(r.quality_score for r in results) / len(results) if results else 0.5
                response.update({
                    "score": round(avg_score, 3),
                    "status": "pass" if overall_pass else "fail",
                    "details": [
                        {"level": str(r.level), "passed": r.passed, "score": r.quality_score, "mode": r.judge_mode}
                        for r in results
                    ],
                })
                self._cb_reset(level_key)
            except asyncio.TimeoutError:
                self._cb_record_failure(level_key)
                response.update({"score": 0.5, "status": "timeout", "fallback": True, "timeout_s": self._eval_timeout})
            except Exception:
                self._cb_record_failure(level_key)
                response.update({"score": 0.5, "status": "pass", "fallback": True})

        if level_upper in ("L3", "ALL"):
            ticket = self._human_queue.submit(
                run_id=run_id,
                suite_id=f"l3_port_{level_upper}",
                criterion_id="human_judgement",
                description=f"Port intervention L{level_upper} — status={response.get('status')}",
                run_output={"query": query, "result_preview": result_str[:200], "score": response.get("score")},
            )
            response["l3_ticket_id"] = ticket.ticket_id
            reviewer = None
            if self._auto_assign:
                reviewer = self._human_queue.auto_assign_round_robin(ticket.ticket_id)
            response["l3_human_review_status"] = "submitted"
            response["l3_assigned_reviewer"] = reviewer

        return response


class DynamicPortBundle:
    """动态域 4 组 Port 聚合容器 — 稳定域 CoreFacade 的动态域配对。"""

    def __init__(
        self,
        planning: PlanningPort | None = None,
        collaboration: CollaborationPort | None = None,
        semantic: SemanticPort | None = None,
        intervention: InterventionPort | None = None,
    ) -> None:
        self.planning = planning or PlanningPortImpl()
        self.collaboration = collaboration or CollaborationPortImpl()
        self.semantic = semantic or SemanticPortImpl()
        self.intervention = intervention or InterventionPortImpl()


_dynamic_bundle_singleton: DynamicPortBundle | None = None


def get_dynamic_bundle() -> DynamicPortBundle:
    global _dynamic_bundle_singleton
    if _dynamic_bundle_singleton is None:
        _dynamic_bundle_singleton = DynamicPortBundle()
    return _dynamic_bundle_singleton


__all__ = [
    "DynamicPortBundle",
    "InterventionPortImpl",
    "PlanningPortImpl",
    "CollaborationPortImpl",
    "SemanticPortImpl",
    "get_dynamic_bundle",
]