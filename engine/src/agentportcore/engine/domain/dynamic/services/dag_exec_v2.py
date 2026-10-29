from __future__ import annotations

import logging
import threading
import time
from typing import Any

from agentportcore.engine.domain.dynamic.services.conditional_expr_engine import (
    ConditionalExpressionError,
    ConditionalExpressionEvaluator,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagSession
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode


class DagExecutorV2:
    """融合 ExecutionMode 路由 + SubagentExecutor + Blackboard + Federation + Handoff 的 DAG 执行引擎.

    五种模式路由:
    - ISOLATED:      SubagentExecutor (独立 Sandbox, 幂等 child_thread_id, 工具裁剪)
    - COLLABORATIVE: Blackboard 读写, 平级共享
    - FEDERATED:     FederationRouter.route_node() 跨引擎调度
    - HANDOFF:       HandOffContext 序列化 → 传递给下一个 DagNode
    - CONDITIONAL:   ConditionalExpressionEvaluator 求值 → 分支选择
    """

    _METRICS: dict[str, Any] | None = None
    _METRICS_LOCK = threading.Lock()
    _WAVE_METRICS: dict[str, dict[str, Any]] = {}
    _WAVE_METRICS_LOCK = threading.Lock()

    @classmethod
    def _ensure_metrics(cls) -> dict[str, Any]:
        if cls._METRICS is None:
            cls._METRICS = {
                "wave_count": 0,
                "node_count": 0,
                "completed_count": 0,
                "failed_count": 0,
                "skipped_count": 0,
                "federated_count": 0,
                "handoff_count": 0,
                "total_wave_latency_ms": 0.0,
                "total_node_latency_ms": 0.0,
            }
        return cls._METRICS

    @classmethod
    def get_metrics(cls) -> dict[str, Any]:
        d = cls._ensure_metrics()
        return {k: v for k, v in d.items()}

    @classmethod
    def reset_metrics(cls) -> None:
        cls._METRICS = None

    def __init__(
        self,
        *,
        blackboard: Any | None = None,
        subagent_executor: Any | None = None,
        federation_router: Any | None = None,
        handoff_serializer: Any | None = None,
        task_handler: Any | None = None,
        validator: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._blackboard = blackboard
        self._subagent_executor = subagent_executor
        self._federation_router = federation_router
        self._handoff_serializer = handoff_serializer
        self._task_handler = task_handler
        self._conditional_eval = ConditionalExpressionEvaluator()
        self._validator = validator
        self._logger = logger or logging.getLogger(__name__)

    async def execute_wave(
        self,
        wave_nodes: list[DagNode],
        session: DagSession,
        context: dict[str, Any] | None = None,
    ) -> None:
        """执行一个 wave (并行分组).

        融合方案 #1: priority_queue 真实调度 —— wave 内按 DagNode.priority 排序,
        如果 session.priority_queue 有待执行节点则在 wave 前插队执行.
        """
        import asyncio
        import heapq

        if self._validator is not None and wave_nodes:
            try:
                modes_seen: set[str] = set()
                has_predecessor_map: dict[str, bool] = {}
                if session.dag_plan is not None:
                    for node_id, dag_node in session.dag_plan.node_map.items():
                        deps = getattr(dag_node, "depends_on", []) or []
                        has_predecessor_map[node_id] = len(deps) > 0
                for node in wave_nodes:
                    mode_val = getattr(getattr(node, "execution_mode", None), "value", None)
                    if mode_val is None:
                        continue
                    modes_seen.add(mode_val)
                if modes_seen:
                    has_any_predecessor = any(
                        has_predecessor_map.get(getattr(n, "node_id", ""), False) for n in wave_nodes
                    )
                    if hasattr(self._validator, "validate_handoff"):
                        self._validator.validate_handoff(sorted(modes_seen), has_any_predecessor)
                    elif hasattr(self._validator, "validate"):
                        self._validator.validate(sorted(modes_seen))
            except Exception as exc:
                self._logger.warning(
                    "ExecutionMode validator rejected wave modes=%s: %s — proceeding anyway",
                    sorted(modes_seen) if 'modes_seen' in dir() else [], exc,
                )

        ctx = context or {}
        if self._blackboard is not None:
            run_id = getattr(session, 'dag_thread_id', None) or ctx.get('session_id')
            try:
                snapshot = self._blackboard.export_for_isolated_node(run_id=run_id)
                ctx.update(snapshot)
            except ValueError as exc:
                self._logger.warning("Blackboard snapshot too large (%s) — proceeding without full snapshot", exc)
            except Exception:
                pass

        node_map = session.dag_plan.node_map

        if session.priority_queue:
            pq_nodes: list[DagNode] = []
            remaining_pq: list[tuple[int, str]] = []
            for prio, nid in session.priority_queue:
                if nid in node_map and node_map[nid].status not in ("completed", "failed", "skipped"):
                    pq_nodes.append(node_map[nid])
                else:
                    remaining_pq.append((prio, nid))
            session.priority_queue = remaining_pq
            if pq_nodes:
                self._logger.info("priority_queue: %d nodes preempt wave execution", len(pq_nodes))
                await self._run_nodes_sorted(pq_nodes, session, ctx)

        sorted_nodes = sorted(
            wave_nodes,
            key=lambda n: (n.priority if hasattr(n, "priority") else 50, n.node_id),
            reverse=False,
        )

        conditional_skipped: list[str] = []
        actual_run: list[DagNode] = []
        for node in sorted_nodes:
            if node.execution_mode == ExecutionMode.CONDITIONAL:
                allowed = set(ctx.keys()) | {"node", "context", "session"}
                try:
                    self._conditional_eval.set_allowed_names(allowed)
                except Exception:
                    pass
                should_run = self._evaluate_conditional(node, ctx)
                if not should_run:
                    self._logger.info("Condition skipped node %s (expr=%s)", node.node_id, node.condition_expr)
                    node.status = "skipped"
                    conditional_skipped.append(node.node_id)
                    continue
            actual_run.append(node)

        if conditional_skipped:
            self._skip_downstream_of_skipped(session, conditional_skipped)

        await self._run_nodes_sorted(actual_run, session, ctx)

    async def _run_nodes_sorted(
        self,
        nodes: list[DagNode],
        session: DagSession,
        context: dict[str, Any],
    ) -> None:
        import asyncio

        from agentportcore.engine.config.settings import get_settings

        session.active_nodes = [n.node_id for n in nodes if getattr(n, "status", "") in ("running", "pending")]
        semaphore = asyncio.Semaphore(get_settings().dag_wave_concurrency)

        async def _bounded(node: DagNode) -> None:
            async with semaphore:
                await self._execute_single_node(node, session, context)

        tasks = [_bounded(node) for node in nodes]
        if tasks:
            await asyncio.gather(*tasks)
        session.active_nodes = []

    def _skip_downstream_of_skipped(self, session: DagSession, skipped_node_ids: list[str]) -> None:
        """融合方案 #6: CONDITIONAL 分支跳过非目标节点.

        被跳过的节点的下游依赖节点如果有所有依赖都被跳过 → 也标记 skipped.
        """
        node_map = session.dag_plan.node_map
        all_skipped = set(skipped_node_ids)
        changed = True
        while changed:
            changed = False
            for nid, node in node_map.items():
                if node.status != "pending" or nid in all_skipped:
                    continue
                deps = getattr(node, "depends_on", []) or []
                if deps and all(d in all_skipped for d in deps):
                    node.status = "skipped"
                    all_skipped.add(nid)
                    changed = True

    async def _execute_single_node(
        self,
        node: DagNode,
        session: DagSession,
        context: dict[str, Any],
    ) -> None:
        start = time.monotonic()
        node.status = "running"

        try:
            output: Any = None

            if node.execution_mode == ExecutionMode.ISOLATED and self._subagent_executor is not None:
                parent_run = type("Run", (), {
                    "id": session.dag_thread_id,
                    "conversation_thread_id": session.dag_thread_id,
                    "run_type": None,
                    "created_by_run_id": session.parent_run_id,
                })()
                iso_ctx = self._apply_handoff_context(dict(context))
                iso_ctx.setdefault("handoff_thread_id", getattr(node, "thread_id", None) or "")
                parent_depth = int(context.get("subagent_depth", 0) or 0)
                result = await self._subagent_executor.execute_isolated(
                    node=node,
                    parent_run=parent_run,
                    config_instance=type("Inst", (), {"instance_id": node.config_instance_id})(),
                    blackboard_snapshot=iso_ctx,
                    dag_thread_id=session.dag_thread_id,
                    parent_subagent_depth=parent_depth,
                )
                node.thread_id = result.child_thread_id
                node.result = result.output
                if result.status_code == 409:
                    node.status = "busy"
                    node.error = result.error
                elif result.status_code == 403:
                    node.status = "forbidden"
                    node.error = result.error
                else:
                    node.status = "completed" if result.succeeded else "failed"

            elif node.execution_mode == ExecutionMode.FEDERATED and self._federation_router is not None:
                ep = self._federation_router.route_node(node.node_id, node.agent_slug)
                if ep is None:
                    raise RuntimeError(f"no healthy federation endpoint for {node.agent_slug}")
                try:
                    node.result = await self._execute_federated_with_timeout(
                        node, session, ep, context, max_retries=2, timeout_s=15.0,
                    )
                    node.status = node.result.get("status", "federated")
                except Exception as e:
                    node.result = {"federated_to": getattr(ep, "engine_id", "unknown"), "error": str(e)}
                    node.status = "federated_failed"

            elif node.execution_mode == ExecutionMode.HANDOFF:
                ctx = self._apply_handoff_context(context)
                handoff = self._serialize_handoff(ctx, node)
                handoff_tid = f"handoff_{session.dag_thread_id}_{node.node_id}"
                node.result = handoff
                node.status = "handoff_ready"
                node.thread_id = handoff_tid
                if isinstance(node.result, dict):
                    node.result["handoff_thread_id"] = handoff_tid
                if self._blackboard is not None:
                    try:
                        self._blackboard.write(
                            run_id=session.dag_thread_id,
                            key=f"handoff_from_{node.node_id}",
                            value={"handoff_thread_id": handoff_tid, "agent_slug": node.agent_slug},
                            writer=node.node_id,
                        )
                    except Exception:
                        pass

            elif self._task_handler is not None:
                output = await self._task_handler(node.node_id)
                node.result = output
                node.status = "completed"
            else:
                try:
                    from agentportcore.engine.agents.registry import agent_registry
                    agent = await agent_registry.get(node.agent_slug)
                    if agent is None:
                        raise RuntimeError(f"agent not registered: {node.agent_slug}")
                except Exception:
                    raise
                node.status = "completed"

            if self._blackboard is not None and node.result is not None:
                key = node.output_key or f"{node.node_id}_result"
                try:
                    self._blackboard.write(
                        run_id=session.dag_thread_id,
                        key=key,
                        value=node.result,
                        writer=node.node_id,
                    )
                except Exception:
                    pass

            if (
                node.status in ("completed", "handoff_ready", "federated")
                and self._blackboard is not None
                and getattr(node, "result", None) is not None
            ):
                try:
                    import json as _json

                    jsonable = _json.loads(_json.dumps(node.result, default=str))
                    self._blackboard.import_from_isolated_node(
                        run_id=session.dag_thread_id,
                        isolated_key=f"isolated_{node.node_id}_export",
                        data={key: jsonable},
                    )
                except Exception:
                    pass

        except Exception as exc:
            self._logger.error("Node %s failed: %s", node.node_id, exc)
            node.status = "failed"
            node.error = str(exc)

        node.latency_ms = (time.monotonic() - start) * 1000

        try:
            from agentportcore.engine.infrastructure.observability.metrics import metrics as _m
            _hists = getattr(_m, "_histograms", {})
            _hist = _hists.get("dag_wave_duration_ms")
            if _hist is not None:
                _hist.observe((time.monotonic() - start) * 1000)
        except Exception:
            pass


    @classmethod
    def record_wave_metric(cls, wave_id: str, key: str, value) -> None:
        """Wave 级 metrics 写入, 自动初始化 wave dict."""
        with cls._WAVE_METRICS_LOCK:
            if wave_id not in cls._WAVE_METRICS:
                cls._WAVE_METRICS[wave_id] = {}
            cls._WAVE_METRICS[wave_id][key] = value

    @classmethod
    def get_wave_metrics(cls, wave_id: str) -> dict:
        with cls._WAVE_METRICS_LOCK:
            return dict(cls._WAVE_METRICS.get(wave_id, {}))

    @classmethod
    def clear_wave_metrics(cls, wave_id: str) -> None:
        with cls._WAVE_METRICS_LOCK:
            cls._WAVE_METRICS.pop(wave_id, None)

    def _evaluate_conditional(self, node: DagNode, context: dict[str, Any]) -> bool:
        from agentportcore.engine.domain.dynamic.services.conditional_expr_engine import (
            ConditionalExpressionPermissionError,
        )
        if not node.condition_expr:
            return True
        try:
            result = self._conditional_eval.evaluate(node.condition_expr, context)
            return bool(result)
        except ConditionalExpressionPermissionError as exc:
            self._logger.warning("Condition expr blocked by whitelist for node %s: %s", node.node_id, exc)
            node.status = "blocked"
            return False
        except ConditionalExpressionError as exc:
            self._logger.warning("Condition eval failed for node %s: %s", node.node_id, exc)
            return False

    def _serialize_handoff(self, context: dict[str, Any], node: DagNode) -> dict[str, Any]:
        import json

        payload = {
            "handoff_from": node.node_id,
            "agent_slug": node.agent_slug,
            "context_keys": list(context.keys()),
            "context": context,
            "timestamp": time.time(),
        }
        try:
            json.dumps(payload, default=str)
            return payload
        except TypeError:
            return {"handoff_from": node.node_id, "context_keys": list(context.keys()), "timestamp": time.time()}
    # ── 融合方案 M9/M10/M11: 完整执行链路增强 ──────────────────────────

    def _apply_handoff_context(self, context: dict[str, Any]) -> dict[str, Any]:
        """从上一个 HANDOFF 节点的 Blackboard 写入中恢复上下文."""
        if self._blackboard is None:
            return context
        handoff_keys = [k for k in context if "handoff" in k.lower() or "_handoff" in k.lower()]
        recovered: dict[str, Any] = {}
        for key in handoff_keys:
            try:
                val = self._blackboard.read(run_id=context.get("session_id", ""), key=key)
                if val is not None:
                    recovered[key] = val
            except Exception:
                pass
        if recovered:
            merged = dict(context)
            merged.update(recovered)
            return merged
        return context

    async def _execute_federated_with_timeout(
        self,
        node: DagNode,
        session: DagSession,
        endpoint: Any,
        context: dict[str, Any],
        *,
        max_retries: int = 2,
        timeout_s: float = 30.0,
        visited_engines: list[str] | None = None,
        hop_count: int = 0,
    ) -> dict[str, Any]:
        endpoint_id = getattr(endpoint, "engine_id", "")
        blocked: list[str] = []
        mode_config = getattr(node, "resolved_mode_config", None)
        if mode_config is not None:
            try:
                from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor

                _, blocked = SubagentExecutor.apply_tool_policy_with_blocked([], mode_config)
            except Exception:
                pass

        visited = list(visited_engines or [])
        if endpoint_id and endpoint_id not in visited:
            visited.append(endpoint_id)

        payload = {
            "node_id": node.node_id,
            "agent_slug": node.agent_slug,
            "task": getattr(node, "prompt", "") or getattr(node, "description", ""),
            "dag_thread_id": session.dag_thread_id,
            "session_context": {k: v for k, v in context.items() if k != "_wave"},
            "execution_mode": getattr(node.execution_mode, "value", str(node.execution_mode)),
            "parent_run_id": session.parent_run_id,
            "replan_round": session.replan_round,
            "blocked_tools": blocked,
            "visited_engines": visited,
            "hop_count": hop_count + 1,
        }
        fr = getattr(self, "_federation_router", None)
        if fr is not None and hasattr(fr, "httpx_call_with_retry"):
            result = await fr.httpx_call_with_retry(
                endpoint=endpoint,
                payload=payload,
                max_retries=max_retries,
                timeout_s=timeout_s,
                node_id=node.node_id,
            )
            result.setdefault("agent_slug", node.agent_slug)
            return result
        engine_id = getattr(endpoint, "engine_id", "unknown")
        return {"federated_to": engine_id, "status": "failed", "error": "no_federation_router"}

    def _resolve_conditional_branch(self, node: DagNode, session: DagSession) -> str | None:
        """解析 CONDITIONAL 节点的分支目标节点 ID.

        根据 condition_expr 的 result 分支 + DagPlan.branch_map 或
        DagNode.branches 字段决定下一个要执行的 node_id.
        """
        branches = getattr(node, "branches", None) or {}
        if not branches:
            return None
        try:
            result = self._conditional_eval.evaluate(node.condition_expr or "True", {})
        except ConditionalExpressionError:
            return branches.get("false") or branches.get("default")
        return branches.get("true" if bool(result) else "false") or branches.get("default")