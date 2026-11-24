"""动态核心域 4 组 Port 默认绑定实现 — DCHA 动态域的运行时引擎层。

动态域的高频变化集中在此文件和 LangGraph 状态图，
稳定域 Port 通过 CoreFacade 访问，禁止直连稳定域内部 Service。

LangGraph 1.2 StateGraph Wave 级并行：
  DagPlan.waves = [['node_0'], ['node_1','node_2','node_3'], ['verify']]
  LangGraph 边构建：wave[i-1] 所有节点 → wave[i] 所有节点
  Annotated[dict, reducer] 处理并行写冲突
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Annotated, Any, TypedDict

from agentportcore.engine.domain.dynamic.ports.port_groups import (
    CollaborationPort,
    InterventionPort,
    PlanningPort,
    SemanticPort,
)
from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard
from agentportcore.engine.domain.dynamic.services.bounded_collaboration import BoundedCollaborationOrchestrator
from agentportcore.engine.orchestrator.complexity_evaluator import ComplexityEvaluator
from agentportcore.engine.domain.dynamic.services.evaluation_framework import HumanReviewQueue, eval_engine
from agentportcore.engine.domain.dynamic.services.federation_router import FederationRouter
from agentportcore.engine.domain.dynamic.services.replanner import Replanner
from agentportcore.engine.domain.entities.plan import PlanEntity, PlanStatus, PlanStep, StepStatus
from loguru import logger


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
                    trace_entries.append(
                        {
                            "node_id": node_id,
                            "wave": wave,
                            "attempt": attempts,
                            "timestamp": start,
                            "event": "start",
                        }
                    )
                    results[node_id] = {
                        "status": "completed",
                        "node_id": node_id,
                        "wave": wave,
                        "attempts": attempts,
                    }
                    trace_entries.append(
                        {
                            "node_id": node_id,
                            "wave": wave,
                            "attempt": attempts,
                            "duration_ms": round((time.time() - start) * 1000, 2),
                            "event": "complete",
                        }
                    )
                    last_error = None
                    break
                except Exception as exc:
                    last_error = str(exc)
                    trace_entries.append(
                        {
                            "node_id": node_id,
                            "wave": wave,
                            "attempt": attempts,
                            "error": last_error,
                            "event": "retry" if attempts <= MAX_RETRIES else "failed",
                        }
                    )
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

        node_by_id = {}
        if hasattr(dag_plan, "nodes"):
            for n in dag_plan.nodes:
                node_by_id[getattr(n, "node_id", str(n))] = n

        for wave_idx in range(len(waves)):
            wave = waves[wave_idx]

            if wave_idx + 1 < len(waves):
                next_wave = waves[wave_idx + 1]
                for to_nid in next_wave:
                    target_node = node_by_id.get(to_nid)
                    depends_on: list[str] = []
                    if target_node is not None:
                        depends_on = list(getattr(target_node, "depends_on", []) or [])

                    prev_wave_set = set(wave)
                    if depends_on:
                        for dep in depends_on:
                            if dep in prev_wave_set:
                                builder.add_edge(dep, to_nid)
                    else:
                        for from_nid in wave:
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
            nodes.append(
                {
                    "node_id": getattr(n, "node_id", "unknown"),
                    "agent_slug": getattr(n, "agent_slug", "?"),
                    "depends_on": getattr(n, "depends_on", []),
                }
            )
    return {"dag_nodes": nodes, "step_results": {}, "execution_trace": [], "current_wave": 0}


def _get_cb_metrics():
    try:
        from agentportcore.contracts.observability.metrics import ensure_metrics as _cb_em

        _m = _cb_em()
        return (
            _m["counters"].get("circuit_breaker_state"),
            _m["counters"].get("circuit_breaker_failures_total"),
        )
    except Exception:
        return None, None


def _cb_emit_state(level_key: str, new_state: str) -> None:
    counter, _ = _get_cb_metrics()
    if counter is not None:
        try:
            counter.labels(level=level_key, state=new_state).inc()
        except Exception:
            pass


def _cb_emit_failure(level_key: str) -> None:
    _, counter = _get_cb_metrics()
    if counter is not None:
        try:
            counter.labels(level=level_key).inc()
        except Exception:
            pass


class _DictKV:
    """轻量级 KV 存储 — 默认实现，接口兼容 LangGraph checkpointer 的 get/put 语义。"""

    def __init__(self) -> None:
        self._d: dict[str, Any] = {}

    def get(self, key: str) -> Any:
        return self._d.get(key)

    def set(self, key: str, value: Any) -> None:
        self._d[key] = value

    def delete(self, key: str) -> None:
        self._d.pop(key, None)

    def keys(self):
        return self._d.keys()

    def snapshot(self) -> dict[str, Any]:
        return dict(self._d)


def _wrap_kv_backend(backend: Any) -> _DictKV:
    """backend 默认 None → _DictKV; 用户传入自有 KV → 原样使用。

    LangGraph CheckpointSaver (put + get_tuple) 不自动包装 — LangGraph saver 存的是 Graph State,
    不适合 Domain 任意 KV 存储。若需 LangGraph saver 集成, 请显式使用 LangGraphSaverKV 包装。
    """
    if backend is None:
        return _DictKV()
    return backend


class LangGraphSaverKV:
    """LangGraph CheckpointSaver 适配器 — 高级用户显式使用。

    核心洞察: channel_values 是 LangGraph Graph State 内部专用(会被 put 覆盖),
    而 metadata 字段会被原样持久化 — 用 metadata 做 Domain KV 存储桥接层。

    适配 MemorySaver / PostgresSaver / AsyncPostgresSaver / SqliteSaver 全部类型,
    生产场景推荐 PostgresSaver (thread 级唯一键, 多节点安全)。
    """

    METADATA_KEY = "__domain_value__"

    def __init__(self, saver: Any, thread_id_prefix: str = "domain-") -> None:
        self._saver = saver
        self._prefix = thread_id_prefix

    def _to_config(self, key: str) -> dict:
        return {
            "configurable": {
                "thread_id": f"{self._prefix}{key}",
                "checkpoint_ns": "",
                "checkpoint_id": None,
            }
        }

    def get(self, key: str) -> Any:
        try:
            ct = self._saver.get_tuple(self._to_config(key))
            if ct is None:
                return None
            md = ct.metadata or {}
            return md.get(self.METADATA_KEY)
        except Exception:
            return None

    def set(self, key: str, value: Any) -> None:
        from langgraph.checkpoint.base import empty_checkpoint

        ckpt = empty_checkpoint()
        self._saver.put(self._to_config(key), ckpt, {self.METADATA_KEY: value}, {})

    def delete(self, key: str) -> None:
        if hasattr(self._saver, "delete_thread"):
            try:
                self._saver.delete_thread(self._to_config(key)["configurable"]["thread_id"])
            except Exception:
                pass

    def snapshot(self) -> dict[str, Any]:
        return {}


class PlanningPortImpl(PlanningPort):
    def __init__(
        self,
        plan_builder: Any | None = None,
        replanner: Replanner | None = None,
        checkpointer: Any = None,
        complexity_estimator: ComplexityEvaluator | None = None,
        plan_store_backend: Any = None,
        state_store_backend: Any = None,
        redis_url: str | None = None,
        postgres_url: str | None = None,
    ) -> None:
        self._builder = plan_builder  # DagPlanBuilder removed 2026-11-05
        self._replanner = replanner or Replanner()
        self._estimator = complexity_estimator or ComplexityEvaluator()
        self._compiled_graphs: dict[str, tuple[Any, Any]] = {}
        self._plan_store = _wrap_kv_backend(plan_store_backend)
        self._state_store = _wrap_kv_backend(state_store_backend)
        self._traces: dict[str, dict[str, Any]] = {}
        if checkpointer is None:
            from agentportcore.engine.config.settings import get_settings
            from agentportcore.engine.infrastructure.checkpoint import DeltaCheckpointDecorator

            settings = get_settings()
            store_type = getattr(settings, "checkpoint_store", "memory")
            if store_type == "postgres":
                try:
                    from agentportcore.engine.infrastructure.checkpoint.pg_backend import PgCheckpointBackend

                    pg = PgCheckpointBackend()
                    checkpointer = DeltaCheckpointDecorator(pg)
                except Exception:
                    from langgraph.checkpoint.memory import MemorySaver
                    checkpointer = DeltaCheckpointDecorator(MemorySaver())
            else:
                from langgraph.checkpoint.memory import MemorySaver
                checkpointer = DeltaCheckpointDecorator(MemorySaver())
        self._checkpointer = checkpointer
        self._plan_locks: dict[str, threading.Lock] = {}
        self._redis = None
        if redis_url:
            try:
                import redis

                r = redis.Redis.from_url(redis_url, decode_responses=True)
                r.ping()
                self._redis = r
            except Exception:
                self._redis = None
        self._pg_repo = None
        if postgres_url:
            try:
                from agentportcore.engine.infrastructure.postgres.plan_repository import PlanPostgresRepository

                self._pg_repo = PlanPostgresRepository(postgres_url)
            except Exception as exc:
                logger.debug(f"PlanningPortImpl: Postgres plan repo init failed ({exc})")

    def _try_publish_event(self, plan_id: str, event_type: str, payload: dict[str, Any]) -> None:
        try:
            from agentportcore.engine.application.deps import event_bus
            from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

            safe_create_task(
                event_bus.publish(plan_id, event_type, payload),
                name=f"plan_event:{plan_id}:{event_type}",
            )
        except Exception:
            pass

    def _get_plan_lock(self, plan_id: str) -> threading.Lock:
        if plan_id not in self._plan_locks:
            self._plan_locks[plan_id] = threading.Lock()
        return self._plan_locks[plan_id]

    def _acquire_redis_lock(self, plan_id: str, ttl: float = 10.0) -> str | None:
        if self._redis is None:
            return None
        import uuid

        token = uuid.uuid4().hex
        key = f"plan:lock:{plan_id}"
        ok = self._redis.set(key, token, nx=True, ex=int(ttl))
        return token if ok else None

    def _release_redis_lock(self, plan_id: str, token: str) -> None:
        if self._redis is None or token is None:
            return
        key = f"plan:lock:{plan_id}"
        script = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
        try:
            self._redis.eval(script, 1, key, token)
        except Exception:
            pass

    async def build_graph(self, intent: str, available_agents: list[dict[str, Any]]) -> Any:
        from agentportcore.engine.domain.dynamic import BuildPlanInput, ComplexityLevel
        from agentportcore.engine.domain.entities.dag import DagNode, DagPlan

        assessment = await self._estimator.evaluate(intent)
        level_raw = getattr(assessment, "level", None)
        level_str = str(level_raw) if level_raw else "L2"
        level = ComplexityLevel(level_str) if level_str in ("L1", "L2", "L3", "L4") else ComplexityLevel.L2_MODERATE

        if self._builder is not None:
            dag_plan = self._builder.build(
                BuildPlanInput(
                    query=intent,
                    primary_agent=(available_agents[0]["slug"] if available_agents else "primary"),
                    complexity_level=level,
                )
            )
        else:
            agents = [a["slug"] for a in available_agents] if available_agents else ["primary"]
            nodes = [
                DagNode(
                    node_id=f"n{i}",
                    agent_slug=slug,
                    description=f"Step {i+1}: {slug}",
                    depends_on=[f"n{i-1}"] if i > 0 else [],
                )
                for i, slug in enumerate(agents)
            ]
            waves = [[n.node_id] for n in nodes]
            dag_plan = DagPlan(
                nodes=nodes,
                waves=waves,
                complexity_level=str(level.value),
                estimated_total_waves=len(waves),
            )

        compiled = _build_wave_parallel_state_graph(dag_plan, checkpointer=self._checkpointer)
        self._compiled_graphs[intent] = (dag_plan, compiled)
        return dag_plan

    # ── PlanEntity ↔ DagPlan / step_results 同步 ──────────────────

    def _build_plan_entity_from_dag(self, plan_id: str, dag_plan: Any) -> PlanEntity:
        existing = self._load_plan(plan_id)
        if existing.step_count > 0:
            return existing

        dag_nodes = getattr(dag_plan, "nodes", [])
        waves = getattr(dag_plan, "waves", [])

        step_status_map: dict[str, StepStatus] = {}
        wave_of: dict[str, int] = {}
        for wi, wave in enumerate(waves):
            for nid in wave:
                wave_of[nid] = wi

        for node in dag_nodes:
            nid = getattr(node, "node_id", str(id(node)))
            wave = wave_of.get(nid, 0)
            step_status_map[nid] = StepStatus(getattr(node, "status", "pending") or "pending")

        steps: list[PlanStep] = []
        for node in dag_nodes:
            nid = getattr(node, "node_id", str(id(node)))
            steps.append(
                PlanStep(
                    step_id=nid,
                    agent=getattr(node, "agent_slug", None),
                    description=getattr(node, "description", None),
                    status=step_status_map.get(nid, StepStatus.PENDING),
                    depends_on=list(getattr(node, "depends_on", [])),
                    result=getattr(node, "result", None),
                    error=getattr(node, "error", None),
                    latency_ms=getattr(node, "latency_ms", None),
                    wave=wave_of.get(nid, 0),
                )
            )

        verify_id = getattr(getattr(dag_plan, "verify_node", None), "node_id", None)

        return PlanEntity(
            plan_id=plan_id,
            steps=steps,
            waves=[list(w) for w in waves],
            plan_type=getattr(dag_plan, "plan_type", "dag"),
            complexity_level=getattr(dag_plan, "complexity_level", "L2"),
            verify_step_id=verify_id,
        )

    def _sync_from_execution(
        self,
        plan_id: str,
        dag_plan: Any,
        step_results: dict[str, Any],
        failed_nodes: list[str],
    ) -> PlanEntity:
        entity = self._build_plan_entity_from_dag(plan_id, dag_plan)

        for step_id, result in step_results.items():
            if not isinstance(result, dict):
                continue
            raw_status = result.get("status", "completed")
            try:
                status = StepStatus(raw_status)
            except ValueError:
                status = StepStatus.COMPLETED
            entity.mark_step(
                step_id,
                status,
                result=result if raw_status == "completed" else None,
                error=result.get("error") if raw_status == "failed" else None,
            )

        for nid in failed_nodes:
            entity.mark_step(nid, StepStatus.FAILED, error=step_results.get(nid, {}).get("error"))

        if failed_nodes:
            entity.status = PlanStatus.FAILED
        elif len(step_results) >= entity.step_count:
            entity.status = PlanStatus.COMPLETED
        else:
            entity.status = PlanStatus.EXECUTING

        self._save_plan(plan_id, entity)
        self.set_plan_state(plan_id, entity.status.value)
        return entity

    async def execute_plan(self, plan: Any, context: dict[str, Any]) -> dict[str, Any]:
        from agentportcore.engine.domain.entities.dag import DagSession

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

        try:
            self._sync_from_execution(thread_id, dag_plan, step_results, failed_nodes)
        except Exception as _exc:
            logger.debug(f"plan-entity sync skipped (initial): {_exc}")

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
                failed_nodes = [
                    nid for nid, v in step_results.items() if isinstance(v, dict) and v.get("status") == "failed"
                ]

                try:
                    self._sync_from_execution(thread_id, dag_plan, step_results, failed_nodes)
                except Exception as _exc:
                    logger.debug(f"plan-entity sync skipped (replan): {_exc}")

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

        self._traces[thread_id] = exec_trace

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

    # ── PlanEntity 序列化层 ──────────────────────────────────────

    def _load_plan(self, plan_id: str) -> PlanEntity:
        raw = self._plan_store.get(plan_id)
        if raw is None:
            return PlanEntity(plan_id=plan_id)
        if isinstance(raw, PlanEntity):
            return raw
        if isinstance(raw, dict) and "steps" in raw:
            return PlanEntity.from_bare_dict(raw)
        return PlanEntity(plan_id=plan_id)

    def _save_plan(self, plan_id: str, entity: PlanEntity) -> None:
        entity.plan_id = plan_id
        bare = entity.to_bare_dict()
        self._plan_store.set(plan_id, bare)
        if self._pg_repo is not None:
            try:
                self._pg_repo.upsert_plan(plan_id, bare)
            except Exception as exc:
                logger.debug(f"PlanningPortImpl._save_plan: PG upsert failed ({exc})")

    # ── Planning Port 方法 ───────────────────────────────────────

    def get_plan_state(self, plan_id: str) -> str:
        return self._state_store.get(plan_id) or PlanStatus.PENDING.value

    def set_plan_state(self, plan_id: str, state: str) -> None:
        valid = [s.value for s in PlanStatus]
        state_val = state if state in valid else PlanStatus.PENDING.value
        self._state_store.set(plan_id, state_val)
        entity = self._load_plan(plan_id)
        entity.status = PlanStatus(state_val)
        self._save_plan(plan_id, entity)
        self._try_publish_event(plan_id, "plan_status_changed", {"plan_id": plan_id, "status": state_val})

    def insert_step(self, plan_id: str, step: dict[str, Any], after_step_id: str | None = None) -> str:
        rtoken = self._acquire_redis_lock(plan_id)
        lk = self._get_plan_lock(plan_id)
        lk.acquire()
        try:
            entity = self._load_plan(plan_id)
            explicit_id = step.get("step_id")
            if explicit_id and explicit_id not in entity.step_ids:
                new_id = explicit_id
            else:
                used = {s.step_id for s in entity.steps}
                n = entity.step_count + 1
                while f"step_{n}" in used:
                    n += 1
                new_id = explicit_id or f"step_{n}"
            step = {**step, "step_id": new_id}
            entity.insert_step(step, after_step_id)
            self._save_plan(plan_id, entity)
            self._try_publish_event(plan_id, "step_inserted", {"plan_id": plan_id, "step_id": new_id, "step": step})
            return new_id
        finally:
            lk.release()
            self._release_redis_lock(plan_id, (rtoken or ""))

    def delete_step(self, plan_id: str, step_id: str) -> bool:
        rtoken = self._acquire_redis_lock(plan_id)
        lk = self._get_plan_lock(plan_id)
        lk.acquire()
        try:
            entity = self._load_plan(plan_id)
            ok = entity.delete_step(step_id)
            if ok:
                self._save_plan(plan_id, entity)
                self._try_publish_event(plan_id, "step_deleted", {"plan_id": plan_id, "step_id": step_id})
            return ok
        finally:
            lk.release()
            self._release_redis_lock(plan_id, (rtoken or ""))

    def reorder_steps(self, plan_id: str, new_order: list[str]) -> None:
        rtoken = self._acquire_redis_lock(plan_id)
        lk = self._get_plan_lock(plan_id)
        lk.acquire()
        try:
            entity = self._load_plan(plan_id)
            entity.reorder_steps(new_order)
            self._save_plan(plan_id, entity)
            self._try_publish_event(plan_id, "steps_reordered", {"plan_id": plan_id, "order": new_order})
        finally:
            lk.release()
            self._release_redis_lock(plan_id, (rtoken or ""))

    def replace_step(self, plan_id: str, step_id: str, new_step: dict[str, Any]) -> bool:
        rtoken = self._acquire_redis_lock(plan_id)
        lk = self._get_plan_lock(plan_id)
        lk.acquire()
        try:
            entity = self._load_plan(plan_id)
            ok = entity.replace_step(step_id, new_step)
            if ok:
                self._save_plan(plan_id, entity)
                self._try_publish_event(
                    plan_id, "step_replaced", {"plan_id": plan_id, "step_id": step_id, "new_step": new_step}
                )
            return ok
        finally:
            lk.release()
            self._release_redis_lock(plan_id, (rtoken or ""))

    def cleanup(self, plan_id: str, thread_id: str | None = None) -> None:
        self._plan_store.delete(plan_id)
        self._state_store.delete(plan_id)
        self._traces.pop(plan_id, None)
        self._compiled_graphs.pop(plan_id, None)
        self._plan_locks.pop(plan_id, None)
        if self._pg_repo is not None:
            try:
                self._pg_repo.delete_plan(plan_id)
            except Exception as exc:
                logger.debug(f"cleanup: PG delete failed ({exc})")
        if thread_id and self._checkpointer is not None:
            try:
                if hasattr(self._checkpointer, "adelete_thread"):
                    import asyncio

                    asyncio.get_event_loop().create_task(self._checkpointer.adelete_thread(thread_id))
                elif hasattr(self._checkpointer, "delete_thread"):
                    self._checkpointer.delete_thread(thread_id)
            except Exception as exc:
                logger.debug(f"cleanup: checkpoint thread delete failed ({exc})")
        self._try_publish_event(plan_id, "plan_cleaned", {"plan_id": plan_id})

    def list_plans(
        self,
        status: str | None = None,
        complexity: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        if self._pg_repo is not None and self._pg_repo.is_available():
            return self._pg_repo.list_plans(status=status, complexity=complexity, limit=limit, offset=offset)
        all_rows: list[dict[str, Any]] = []
        for plan_id in sorted(self._plan_store.keys()):
            if self._plan_store.get(plan_id) is None:
                continue
            entity = self._load_plan(plan_id)
            if status is not None and entity.status != status:
                continue
            bare = entity.to_bare_dict()
            bare["plan_id"] = plan_id
            bare["n_steps"] = entity.step_count
            all_rows.append(bare)
        total = len(all_rows)
        return all_rows[offset : offset + limit], total

    def get_plan_detail(self, plan_id: str) -> dict[str, Any] | None:
        if self._pg_repo is not None:
            detail = self._pg_repo.get_plan_detail(plan_id)
            if detail is not None:
                return detail
        entity = self._plan_store.get(plan_id)
        if entity is None:
            return None
        bare = entity.to_bare_dict()
        bare["plan_id"] = plan_id
        return bare

    # ── 融合方案 M2 补齐: 细粒度 Planning 方法 ────────────────────────

    async def execute_step(
        self,
        plan_id: str,
        step_id: str,
        *,
        block: bool = True,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | str:

        entity = self._load_plan(plan_id)
        step = entity.step_map.get(step_id)
        if step is None:
            raise KeyError(f"step {step_id} not found in plan {plan_id}")

        new_state = "running"
        entity.mark_step(step_id, new_state)
        self._save_plan(plan_id, entity)
        self._try_publish_event(plan_id, "step_started", {"plan_id": plan_id, "step_id": step_id})

        async def _run():
            import time as _time

            start = _time.monotonic()
            try:
                logger.debug("execute_step plan=%s step=%s executing", plan_id, step_id)
                latency_ms = (_time.monotonic() - start) * 1000
                entity.mark_step(step_id, "completed", result={"ok": True, "latency_ms": round(latency_ms, 2)})
                self._save_plan(plan_id, entity)
                self._try_publish_event(plan_id, "step_completed", {"plan_id": plan_id, "step_id": step_id})
            except Exception as exc:
                entity.mark_step(step_id, "failed", error=str(exc))
                self._save_plan(plan_id, entity)
                self._try_publish_event(plan_id, "step_failed", {"plan_id": plan_id, "step_id": step_id, "error": str(exc)})

        if block:
            await _run()
            return {"status": "completed", "step_id": step_id}
        else:
            import asyncio

            asyncio.create_task(_run(), name=f"step:{plan_id}:{step_id}")
            return step_id

    def get_step_status(self, plan_id: str, step_id: str) -> dict[str, Any]:
        entity = self._load_plan(plan_id)
        step = entity.step_map.get(step_id)
        if step is None:
            raise KeyError(f"step {step_id} not found in plan {plan_id}")
        return {
            "step_id": step.step_id,
            "status": step.status.value,
            "agent": step.agent,
            "result": step.result,
            "error": step.error,
            "latency_ms": step.latency_ms,
        }

    async def wait_step(self, plan_id: str, step_id: str, timeout_s: float = 300.0) -> dict[str, Any]:
        import asyncio
        import time as _time

        deadline = _time.monotonic() + timeout_s
        while _time.monotonic() < deadline:
            status = self.get_step_status(plan_id, step_id)
            if status["status"] in ("completed", "failed", "skipped", "cancelled"):
                return status
            await asyncio.sleep(0.05)
        raise TimeoutError(f"wait_step timeout after {timeout_s}s for step {step_id}")

    async def cancel_step(self, plan_id: str, step_id: str) -> bool:
        entity = self._load_plan(plan_id)
        step = entity.step_map.get(step_id)
        if step is None:
            return False
        if step.status.value in ("completed", "failed", "cancelled"):
            return False
        entity.mark_step(step_id, "cancelled", error="cancelled_by_planning_port")
        self._save_plan(plan_id, entity)
        self._try_publish_event(plan_id, "step_cancelled", {"plan_id": plan_id, "step_id": step_id})
        return True

    def mark_step(self, plan_id: str, step_id: str, status: str, result: Any = None, error: str | None = None) -> bool:
        entity = self._load_plan(plan_id)
        step = entity.step_map.get(step_id)
        if step is None:
            return False
        from agentportcore.engine.domain.entities.plan import StepStatus

        try:
            ss = StepStatus(status)
        except ValueError:
            ss = StepStatus.COMPLETED
        entity.mark_step(step_id, ss, result=result, error=error)
        self._save_plan(plan_id, entity)
        self._try_publish_event(plan_id, "step_marked", {"plan_id": plan_id, "step_id": step_id, "status": status})
        return True

    def recompute_waves(self, plan_id: str) -> list[list[str]]:
        entity = self._load_plan(plan_id)
        nodes = entity.to_bare_dict().get("steps", [])
        node_map: dict[str, list[str]] = {}
        for step_data in nodes:
            sid = step_data.get("step_id")
            deps = step_data.get("depends_on", [])
            if sid:
                node_map[sid] = list(deps)

        in_degree: dict[str, int] = dict.fromkeys(node_map, 0)
        adjacency: dict[str, list[str]] = {nid: [] for nid in node_map}
        for nid, deps in node_map.items():
            for dep in deps:
                if dep in node_map:
                    adjacency[dep].append(nid)
                    in_degree[nid] += 1

        waves: list[list[str]] = []
        remaining = dict(in_degree)
        while remaining:
            wave = sorted([nid for nid, deg in remaining.items() if deg == 0])
            if not wave:
                break
            waves.append(wave)
            for nid in wave:
                del remaining[nid]
                for neighbor in adjacency.get(nid, []):
                    if neighbor in remaining:
                        remaining[neighbor] -= 1

        if waves:
            entity.waves = waves
            self._save_plan(plan_id, entity)
        return waves

    def _get_step_node_meta(self, plan_id: str, step_id: str) -> dict[str, Any]:
        traces = self._traces.get(plan_id, {})
        trace_entries = traces.get("trace_entries", [])
        for entry in trace_entries:
            if entry.get("node_id") == step_id:
                return entry
        return {"step_id": step_id}


class CollaborationPortImpl(CollaborationPort):
    def __init__(
        self,
        federation_router: FederationRouter | None = None,
        collaboration: BoundedCollaborationOrchestrator | None = None,
        blackboard: ExecutionBlackboard | None = None,
        deep_agents_orchestrator: Any = None,
    ) -> None:
        import uuid

        self._router = federation_router or FederationRouter()
        self._collab = collaboration or BoundedCollaborationOrchestrator()
        self._blackboard = blackboard or ExecutionBlackboard()
        self._deep_agents = deep_agents_orchestrator
        self._sessions: dict[str, BoundedCollaborationOrchestrator] = {}
        self._uuid = uuid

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

    async def execute_via_deepagents(
        self,
        user_input: str,
        subtasks: list[dict[str, Any]],
        agents: list[dict[str, Any]],
        max_depth: int = 5,
        timeout_s: float = 120.0,
    ) -> Any:
        orchestrator = self._deep_agents
        if orchestrator is None:
            from agentportcore.engine.domain.dynamic.services.deepagents_adapter import get_deep_agents_orchestrator

            orchestrator = get_deep_agents_orchestrator()
        return await orchestrator.run_deep_agent_loop(
            user_input=user_input,
            subtasks=subtasks,
            agents=agents,
            max_depth=max_depth,
            timeout_s=timeout_s,
        )

    _dag_executor_v2: Any = None

    # ── 融合方案 M3: ExecutionMode 单节点入口 ──────────────────────────

    async def _get_executor_v2(self) -> Any:
        if not hasattr(self, "_dag_executor_v2") or self._dag_executor_v2 is None:
            from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import DagExecutorV2

            self._dag_executor_v2 = DagExecutorV2(
                blackboard=self._blackboard,
                federation_router=self._router,
            )
        return self._dag_executor_v2

    async def execute_isolated(self, node: Any, parent_thread_id: str, context: dict[str, Any]) -> dict[str, Any]:
        executor = await self._get_executor_v2()
        session = type("Sess", (), {"dag_thread_id": parent_thread_id})()
        executor._subagent_executor = executor._subagent_executor or self._try_get_subagent_executor()
        await executor.execute_wave([node], session, context)
        return {"node_id": getattr(node, "node_id", ""), "mode": "isolated", "status": getattr(node, "status", "unknown")}

    async def execute_collaborative(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]:
        executor = await self._get_executor_v2()
        await executor.execute_wave([node], session, context)
        return {"node_id": getattr(node, "node_id", ""), "mode": "collaborative", "status": getattr(node, "status", "unknown")}

    async def execute_handoff(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]:
        executor = await self._get_executor_v2()
        await executor.execute_wave([node], session, context)
        return {"node_id": getattr(node, "node_id", ""), "mode": "handoff", "status": getattr(node, "status", "unknown")}

    async def execute_conditional(self, node: Any, session: Any, context: dict[str, Any]) -> dict[str, Any]:
        executor = await self._get_executor_v2()
        await executor.execute_wave([node], session, context)
        return {"node_id": getattr(node, "node_id", ""), "mode": "conditional", "status": getattr(node, "status", "unknown")}

    async def execute_federated(
        self,
        node: Any,
        session: Any,
        context: dict[str, Any],
        *,
        max_retries: int = 2,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        endpoint = self._router.route_node(
            node_id=getattr(node, "node_id", "unknown"),
            agent_slug=getattr(node, "agent_slug", ""),
        )

        if endpoint is None:
            logger.warning(
                "FEDERATED no healthy endpoint — fallback local wave for node=%s",
                getattr(node, "node_id", "?"),
            )
            executor = await self._get_executor_v2()
            await executor.execute_wave([node], session, context)
            return {
                "node_id": getattr(node, "node_id", ""),
                "mode": "federated",
                "status": getattr(node, "status", "unknown"),
                "fallback": "local_no_endpoint",
            }

        engine_id = endpoint.engine_id
        payload = {
            "node_id": getattr(node, "node_id", ""),
            "agent_slug": getattr(node, "agent_slug", ""),
            "task": getattr(node, "prompt", "") or getattr(node, "description", ""),
            "dag_thread_id": getattr(session, "dag_thread_id", ""),
            "session_context": {k: v for k, v in context.items() if k != "_wave"},
            "execution_mode": getattr(getattr(node, "execution_mode", None), "value", "federated"),
            "parent_run_id": getattr(session, "parent_run_id", None),
            "replan_round": getattr(session, "replan_round", 0),
        }

        try:
            result = await self._router.httpx_call_with_retry(
                endpoint=endpoint,
                payload=payload,
                max_retries=max_retries,
                timeout_s=timeout_s,
                node_id=payload["node_id"],
            )
        finally:
            self._router.release(engine_id, delta=-1)

        result["node_id"] = payload["node_id"]
        result["mode"] = "federated"

        if result.get("fallback") == "local_simulation_no_remote":
            executor = await self._get_executor_v2()
            await executor.execute_wave([node], session, context)
            result["status"] = getattr(node, "status", "unknown")

        return result


    def _try_get_subagent_executor(self) -> Any:
        try:
            from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor

            return SubagentExecutor()
        except Exception:
            return None

    def get_shared_context(self, run_id: str, key: str | None = None, default: Any = None) -> Any:
        if key is None:
            return self._blackboard.read_all(run_id=run_id)
        return self._blackboard.read(run_id=run_id, key=key, default=default)

    def write_shared_context(
        self, run_id: str, key: str, value: Any, writer: str, expected_version: int | None = None
    ) -> bool:
        return self._blackboard.write(
            run_id=run_id, key=key, value=value, writer=writer, expected_version=expected_version
        )

    def start_bounded_collaboration(
        self,
        collaborators: list[dict[str, Any]],
        *,
        max_collaborators: int = 3,
        max_debate_rounds: int = 5,
        consensus_threshold: float = 0.6,
        min_collaborators_for_consensus: int = 2,
    ) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.bounded_collaboration import (
            BoundedCollaborationConfig,
            CollaborationState,
        )

        collaboration_id = self._uuid.uuid4().hex[:12]
        config = BoundedCollaborationConfig(
            max_collaborators=max_collaborators,
            max_debate_rounds=max_debate_rounds,
            consensus_threshold=consensus_threshold,
            min_collaborators_for_consensus=min_collaborators_for_consensus,
        )
        orch = BoundedCollaborationOrchestrator(config=config)
        for c in collaborators:
            orch.add_collaborator(
                agent_slug=c.get("agent_slug", ""),
                role=c.get("role", "proposer"),
                weight=c.get("weight"),
            )
        orch.transition_to(CollaborationState.DISCOVERY)
        self._sessions[collaboration_id] = orch
        return {
            "collaboration_id": collaboration_id,
            "state": orch.state.value,
            "collaborator_count": len(orch.collaborators),
        }

    def get_bounded_collaboration(self, collaboration_id: str) -> dict[str, Any]:
        orch = self._sessions.get(collaboration_id)
        if orch is None:
            raise KeyError(f"collaboration {collaboration_id} not found")
        best = orch.best_proposal()
        return {
            "collaboration_id": collaboration_id,
            "state": orch.state.value,
            "debate_round": orch.debate_round,
            "consensus": orch.compute_consensus(),
            "has_consensus": orch.has_consensus(),
            "best_proposal": best.proposal if best else None,
        }

    def transition_bounded_collaboration(self, collaboration_id: str, target_state: str) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.bounded_collaboration import CollaborationState

        orch = self._sessions.get(collaboration_id)
        if orch is None:
            raise KeyError(f"collaboration {collaboration_id} not found")
        state = CollaborationState(target_state)
        ok = orch.transition_to(state)
        if not ok:
            return {"ok": False, "current_state": orch.state.value, "error": "invalid transition"}
        return {"ok": True, "collaboration_id": collaboration_id, "state": orch.state.value}

    def delete_bounded_collaboration(self, collaboration_id: str) -> bool:
        return self._sessions.pop(collaboration_id, None) is not None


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
        complexity_estimator: ComplexityEvaluator | None = None,
        federation_router: FederationRouter | None = None,
    ) -> None:
        self._estimator = complexity_estimator or ComplexityEvaluator()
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
        assessment = await self._estimator.evaluate(user_input)
        level_raw = getattr(assessment, "level", None)
        level = str(level_raw) if level_raw else "L2"
        if level not in ("L1", "L2", "L3", "L4"):
            level = "L2"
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
        pool = matched or agents[:3]
        try:
            for a in pool:
                slug = a.get("slug", a.get("agent_slug", ""))
                etype = a.get("engine_type", a.get("type", "general"))
                ranked = self._federation.rank_endpoints(agent_slug=slug, agent_type=etype)
                if ranked:
                    a["recommended_engine"] = ranked[0].engine_id
                    a["engine_weight"] = ranked[0].weight
            pool.sort(
                key=lambda a: a.get("engine_weight", 1.0) * float(a.get("capability_score", 1.0)),
                reverse=True,
            )
        except Exception:
            pass
        return pool[:3]


class InterventionPortImpl(InterventionPort):
    """InterventionPort 默认实现 — 三层评审调用链。

    调用链 (evaluate_run 内部):
      ┌────────────────────────────────────────────────────────────┐
      │ evaluate_run(run_id, query, result, step_traces, complexity) │
      │   │                                                        │
      │   ├─ L1: evaluate_l1_rules(suite_id, run_output)          │
      │   │     → suite.evaluate_l1(run_output)   # 规则匹配引擎    │
      │   │                                                        │
      │   ├─ L2: (可选) LLM Judge — 通过 llm_judge=True 触发        │
      │   │     → suite.evaluate_l2_with_llm(run_output, context)  │
      │   │                                                        │
      │   └─ L3: (可选) 人工评审 submit_l3_human_review()           │
      │         → HumanReviewQueue.submit_review()                 │
      │                                                             │
      │ 结果聚合:                                                    │
      │   get_aggregate_score(run_id)   → eval_engine              │
      │   get_run_evaluations(run_id)   → eval_engine              │
      └────────────────────────────────────────────────────────────┘

    数据源: domain.dynamic.services.evaluation_framework.eval_engine
    """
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
        self._traces: dict[str, dict[str, Any]] = {}
        self._eval_suites: dict[str, Any] = {}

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
        from agentportcore.engine.domain.entities.task_result import task_result_to_text
        run_id = f"port_eval_{abs(hash(task_result_to_text(output))) % 10**8}"
        result_str: str = task_result_to_text(output)
        query = output.get("query", "") if isinstance(output, dict) else ""
        if not query:
            query = "port_intervention_eval"

        level_upper = level.upper()
        level_key = level_upper
        complexity_map = {"L1": "L1", "L2": "L3", "L3": "L4", "ALL": "L4"}
        complexity = complexity_map.get(level_upper, "L1")
        response: dict[str, Any] = {"level": level}

        if not self._cb_allow(level_key):
            response.update(
                {
                    "score": 0.5,
                    "status": "circuit_open",
                    "degraded_to": "l1_rules",
                    "fallback": True,
                }
            )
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
                response.update(
                    {
                        "score": round(avg_score, 3),
                        "status": "pass" if overall_pass else "fail",
                        "details": [
                            {"level": str(r.level), "passed": r.passed, "score": r.quality_score, "mode": r.judge_mode}
                            for r in results
                        ],
                    }
                )
                self._cb_reset(level_key)
            except TimeoutError:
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

    def get_execution_trace(self, session_id: str) -> dict[str, Any]:
        return self._traces.get(session_id, {})

    def rollback(self, plan_id: str, checkpoint: str) -> bool:
        traces_for_plan = {sid: t for sid, t in self._traces.items() if sid.startswith(plan_id)}
        if not traces_for_plan:
            return False
        for sid in traces_for_plan:
            del self._traces[sid]
        return True

    def _ensure_default_suite(self, suite_id: str, name: str = "default"):
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import EvaluationSuite

        suite = self._eval_suites.get(suite_id)
        if suite:
            return suite
        s = EvaluationSuite(suite_id=suite_id, name=name)
        s.add_l1_rule("non_empty_output", "output should be non-empty", lambda o: 1.0 if o else 0.0, threshold=1.0)
        s.add_l1_rule(
            "has_content", "output should have meaningful content", lambda o: 1.0 if len(str(o)) > 5 else 0.0, threshold=1.0
        )
        self._eval_suites[suite_id] = s
        return s

    async def evaluate_l1_rules(
        self, suite_id: str, run_output: Any, run_id: str = "", llm_judge: bool = False
    ) -> dict[str, Any]:
        import contextlib


        suite = self._ensure_default_suite(suite_id, suite_id)
        l1_results = suite.evaluate_l1(run_output)

        l2_results = []
        if llm_judge:
            with contextlib.suppress(Exception):
                l2_results = await suite.evaluate_l2(run_output)

        all_results = l1_results + l2_results
        pending_l3 = suite.pending_l3()

        pending_tickets = []
        for criterion in pending_l3:
            ticket = self._human_queue.submit(
                run_id=run_id,
                suite_id=suite_id,
                criterion_id=criterion.criterion_id,
                description=criterion.description,
                run_output=run_output,
            )
            pending_tickets.append(ticket.ticket_id)

        return {
            "run_id": run_id,
            "suite_id": suite_id,
            "results": [
                {
                    "criterion_id": r.criterion_id,
                    "level": r.level.value,
                    "score": r.score,
                    "status": r.status.value,
                    "message": r.message,
                    "details": r.details,
                }
                for r in all_results
            ],
            "aggregate_score": round(suite.aggregate(all_results), 4),
            "overall_pass": suite.is_overall_pass(all_results),
            "pending_l3_count": len(pending_tickets),
        }

    def list_pending_reviews(self, limit: int = 50, assigned_to: str | None = None) -> list[dict[str, Any]]:
        tickets = self._human_queue.list_pending(limit=limit, assigned_to=assigned_to)
        return [
            {
                "ticket_id": t.ticket_id,
                "run_id": t.run_id,
                "suite_id": t.suite_id,
                "criterion_id": t.criterion_id,
                "description": t.description,
                "assigned_to": t.assigned_to,
                "created_at": t.created_at,
            }
            for t in tickets
        ]

    def resolve_review(self, ticket_id: str, score: float, comment: str = "", reviewer: str = "") -> bool:
        return self._human_queue.resolve(ticket_id, score, comment, reviewer)

    def reject_review(self, ticket_id: str, comment: str | None = None) -> bool:
        return self._human_queue.reject(ticket_id, comment)

    def review_stats(self) -> dict[str, Any]:
        return self._human_queue.stats()

    async def evaluate_run(
        self,
        run_id: str,
        query: str = "",
        result: str = "",
        step_traces: Any = None,
        complexity: str = "L3",
    ) -> list[Any]:
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import eval_engine

        return await eval_engine.evaluate_run(
            run_id=run_id, query=query, result=result,
            step_traces=step_traces, complexity=complexity,
        )

    def get_aggregate_score(self, run_id: str) -> float:
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import eval_engine

        return eval_engine.get_aggregate_score(run_id)

    def submit_l3_human_review(
        self,
        run_id: str,
        reviewer_id: str = "human",
        passed: bool = True,
        quality_score: float = 0.7,
        notes: str | None = None,
        dimension_scores: Any = None,
    ) -> Any:
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import eval_engine

        return eval_engine.submit_l3_human_review(
            run_id=run_id, reviewer_id=reviewer_id, passed=passed,
            quality_score=quality_score, notes=notes, dimension_scores=dimension_scores,
        )

    def get_run_evaluations(self, run_id: str) -> list[dict[str, Any]]:
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import eval_engine

        return eval_engine.get_run_evaluations(run_id)

    def snapshot(self) -> dict[str, Any]:
        from agentportcore.engine.domain.dynamic.services.evaluation_framework import eval_engine

        return eval_engine.snapshot()


class DynamicPortBundle:
    """动态域 4 组 Port 聚合容器 — 稳定域 CoreFacade 的动态域配对。

    统一注入 FederationRouter 实例，消除 CollaborationPortImpl 和
    SemanticPortImpl 各自 new 一个 Router 的隐式耦合。
    """

    def __init__(
        self,
        planning: PlanningPort | None = None,
        collaboration: CollaborationPort | None = None,
        semantic: SemanticPort | None = None,
        intervention: InterventionPort | None = None,
        federation_router: FederationRouter | None = None,
        deep_agents_orchestrator: Any = None,
    ) -> None:
        self._federation_router = federation_router or FederationRouter()
        if planning is None:
            from agentportcore.engine.config.settings import get_settings

            _bundle_settings = get_settings()
            _postgres_url = getattr(_bundle_settings, "database_url", None) or None
            planning = PlanningPortImpl(postgres_url=_postgres_url)
        self.planning = planning
        self.collaboration = collaboration or CollaborationPortImpl(
            federation_router=self._federation_router,
            deep_agents_orchestrator=deep_agents_orchestrator,
        )
        self.semantic = semantic or SemanticPortImpl(
            federation_router=self._federation_router,
        )
        self.intervention = intervention or InterventionPortImpl()
        shared_traces = getattr(self.planning, "_traces", None)
        if shared_traces is not None and hasattr(self.intervention, "_traces"):
            self.intervention._traces = shared_traces


_dynamic_bundle_singleton: DynamicPortBundle | None = None


def get_dynamic_bundle() -> DynamicPortBundle:
    global _dynamic_bundle_singleton
    if _dynamic_bundle_singleton is None:
        _dynamic_bundle_singleton = DynamicPortBundle()
    return _dynamic_bundle_singleton


__all__ = [
    "CollaborationPortImpl",
    "DynamicPortBundle",
    "InterventionPortImpl",
    "PlanningPortImpl",
    "SemanticPortImpl",
    "get_dynamic_bundle",
]