from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.domain.dynamic.services.conditional_expr_engine import (
    ConditionalExpressionError,
    ConditionalExpressionEvaluator,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagSession
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode


@dataclass
class _WaveStepResult:
    node_results: list[Any] = field(default_factory=list)
    completed_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    merged_blackboard_keys: list[str] = field(default_factory=list)
    wave_index: int = 0
    total_waves: int = 0
    completed: bool = False
    next_wave_ready: bool = False
    elapsed_ms: float = 0.0


class DagExecutorV2:
    """融合 ExecutionMode 路由 + SubagentExecutor + Blackboard + Federation + Handoff 的 DAG 执行引擎.

    五种模式路由:
    - ISOLATED:      SubagentExecutor (独立 Sandbox, 幂等 child_thread_id, 工具裁剪)
    - COLLABORATIVE: Blackboard 读写, 平级共享
    - FEDERATED:     FederationRouter.route_node() 跨引擎调度
    - HANDOFF:       HandOffContext 序列化 → 传递给下一个 DagNode
    - CONDITIONAL:   ConditionalExpressionEvaluator 求值 → 分支选择
    """

    _METRICS: dict[str, Any] = {}
    _METRICS_LOCK = threading.Lock()
    _WAVE_METRICS: dict[str, dict[str, Any]] = {}
    _WAVE_METRICS_LOCK = threading.Lock()

    @classmethod
    def _default_metrics(cls) -> dict[str, Any]:
        return {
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

    @classmethod
    def _ensure_metrics(cls) -> dict[str, Any]:
        with cls._METRICS_LOCK:
            if not cls._METRICS:
                cls._METRICS = cls._default_metrics()
            return cls._METRICS

    @classmethod
    def get_metrics(cls) -> dict[str, Any]:
        d = cls._ensure_metrics()
        return {k: v for k, v in d.items()}

    @classmethod
    def reset_metrics(cls) -> None:
        with cls._METRICS_LOCK:
            cls._METRICS = cls._default_metrics()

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

        # Phase 19: PlanCompiler 优化结果回传 —— 读取 WaveBalancer/CostEstimator 结果
        wave_optimization = self._extract_compiled_wave_optimization(session)
        ctx["wave_optimization"] = wave_optimization

        # Phase 8 Causal Graph: 显式因果依赖序校验
        causal_violations = self._validate_causal_order(wave_nodes, node_map)
        if causal_violations:
            self._logger.warning(
                "Causal order violations in wave: %s — deferring %d nodes to next wave",
                causal_violations, len(causal_violations),
            )
            wave_nodes = [n for n in wave_nodes if n.node_id not in causal_violations]
            for nid in causal_violations:
                if nid in node_map:
                    node_map[nid].status = "pending"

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
                should_run = await self._evaluate_conditional(node, ctx, run_id=session.dag_thread_id)
                if not should_run:
                    self._logger.info("Condition skipped node %s (expr=%s)", node.node_id, node.condition_expr)
                    node.status = "skipped"
                    conditional_skipped.append(node.node_id)
                    continue
            actual_run.append(node)

        if conditional_skipped:
            self._skip_downstream_of_skipped(session, conditional_skipped)

        await self._run_nodes_sorted(actual_run, session, ctx)

        # Phase 9: MetaCognition wave 完成后评估
        await self._invoke_meta_cognition_wave(session, actual_run, ctx)

        # Phase 8: post-wave 动态节点追加钩子 — 允许外部 hook 基于 wave 结果追加新节点
        self._check_post_wave_expansion(session, actual_run, ctx)

    def _validate_causal_order(
        self,
        wave_nodes: list[DagNode],
        node_map: dict[str, DagNode],
    ) -> list[str]:
        """Phase 8 Causal Graph: 检查 wave 内节点的显式因果依赖是否满足.

        - 对于有 `causes` 字段的节点, 其每个 cause 必须 status == "completed"
        - 违规节点返回其 node_id 列表, 由调用方 defer 到下一波
        - 纯 depends_on 拓扑序 (无显式 causes) 不受影响
        """
        violations: list[str] = []
        for node in wave_nodes:
            causes = getattr(node, "causes", None) or []
            if not causes:
                continue
            for cause_id in causes:
                if cause_id not in node_map:
                    self._logger.warning(
                        "Node %s causes references unknown node %s — ignoring",
                        node.node_id, cause_id,
                    )
                    continue
                cause_node = node_map[cause_id]
                if cause_node.status != "completed":
                    violations.append(node.node_id)
                    self._logger.info(
                        "Causal violation: node %s cannot run until cause %s completes (status=%s)",
                        node.node_id, cause_id, cause_node.status,
                    )
                    break
        return violations

    def _check_post_wave_expansion(
        self,
        session: DagSession,
        actual_run: list[DagNode],
        ctx: dict[str, Any],
    ) -> None:
        try:
            from agentportcore.engine.config.settings import get_settings
            if not get_settings().enable_dynamic_node_manager:
                return
        except Exception:
            return

        hook = ctx.get("post_wave_expansion_hook")
        if not callable(hook):
            return

        try:
            new_nodes = hook(session, actual_run, ctx)
            if new_nodes:
                from agentportcore.engine.domain.dynamic.services.dynamic_node_manager import DynamicNodeManager
                mgr = DynamicNodeManager(logger=self._logger)
                for spec in new_nodes:
                    if isinstance(spec, dict):
                        mgr.append_node(session.dag_plan, **spec)
                self._logger.info("post_wave_expansion: appended %d nodes", len(new_nodes))
        except Exception as exc:
            self._logger.warning("post_wave_expansion hook failed: %s", exc)

    async def _invoke_meta_cognition_wave(
        self,
        session: DagSession,
        wave_nodes: list[DagNode],
        ctx: dict[str, Any],
    ) -> None:
        """Phase 9: wave 完成后调用 MetaCognitionService 进行执行质量评估.

        仅在 settings.enable_meta_cognition=True 时激活.
        评估结果写入 session.metadata + SSE 推送给前端.
        """
        try:
            from agentportcore.engine.config.settings import get_settings
            if not get_settings().enable_meta_cognition:
                return
            from agentportcore.engine.domain.dynamic.services.meta_cognition import (
                MetaCognitionService,
                WaveProgress,
            )
            mc = MetaCognitionService(logger=self._logger)
            plan = session.dag_plan
            wave_index = 0
            for wi, wave in enumerate(getattr(plan, "waves", [])):
                wave_node_ids = {n.node_id for n in wave_nodes}
                if wave_node_ids.intersection(set(wave)):
                    wave_index = wi
                    break
            success_count = sum(1 for n in wave_nodes if getattr(n, "status", "") == "completed")
            failed_count = sum(1 for n in wave_nodes if getattr(n, "status", "") == "failed")
            skipped_count = sum(1 for n in wave_nodes if getattr(n, "status", "") == "skipped")
            errors = [getattr(n, "last_error", "") for n in wave_nodes if getattr(n, "status", "") == "failed"]
            progress = WaveProgress(
                wave_index=wave_index,
                success_count=success_count,
                failed_count=failed_count,
                skipped_count=skipped_count,
                node_status={n.node_id: getattr(n, "status", "") for n in wave_nodes},
                errors=[e for e in errors if e],
            )
            decision = await mc.evaluate_after_wave(plan, wave_index, progress)
            session_metadata = getattr(session, "metadata", None) or {}
            if isinstance(session_metadata, dict):
                session_metadata["last_meta_cognition"] = {
                    "wave_index": wave_index,
                    "action": decision.action,
                    "confidence": decision.confidence,
                    "reason": decision.reason,
                    "suggestion": decision.suggestion,
                }
                session.metadata = session_metadata
            self._logger.info(
                "MetaCognition wave=%d action=%s conf=%.2f reason=%s",
                wave_index, decision.action, decision.confidence, decision.reason[:60],
            )
            run_id = getattr(session, "dag_thread_id", None) or ctx.get("session_id")
            if run_id:
                try:
                    from agentportcore.engine.application.deps import event_bus
                    await event_bus.publish(
                        run_id,
                        "dag_meta_cognition_wave",
                        {
                            "wave_index": wave_index,
                            "action": decision.action,
                            "decision": decision.action,
                            "confidence": decision.confidence,
                            "reason": decision.reason,
                            "suggestion": decision.suggestion,
                            "success_count": success_count,
                            "failed_count": failed_count,
                            "skipped_count": skipped_count,
                        },
                    )
                except Exception as sse_exc:
                    self._logger.debug("MetaCognition SSE publish skipped: %s", sse_exc)
        except Exception as exc:
            self._logger.warning("MetaCognition wave hook skipped: %s", exc)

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

        # Phase 23 A: DagChaosRunner 故障注入 —— 测试模式下随机失败/延迟
        chaos_result = self._apply_chaos_injection(node, session, context)
        if chaos_result is not None:
            node.status = chaos_result.get("status", "failed")
            node.error = chaos_result.get("error", "")
            return

        try:
            output: Any = None

            if node.execution_mode == ExecutionMode.ISOLATED and self._subagent_executor is not None:
                # 9.5 ISOLATED 幂等: 已有 thread_id 直接标记 completed 跳过重复启动
                if getattr(node, "thread_id", None) and node.status not in ("failed", "busy", "forbidden"):
                    self._logger.info("ISOLATED node %s already has thread_id=%s, idempotent skip", node.node_id, node.thread_id)
                    node.status = "completed"
                else:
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

                    _result_value = node.result
                    if hasattr(_result_value, "to_dict"):
                        _result_value = _result_value.to_dict()
                    jsonable = _json.loads(_json.dumps(_result_value, default=str))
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

    async def _evaluate_conditional(
        self, node: DagNode, context: dict[str, Any], run_id: str | None = None,
) -> bool:
        from agentportcore.engine.domain.dynamic.services.conditional_expr_engine import (
            ConditionalExpressionPermissionError,
        )

        try:
            from agentportcore.engine.config.settings import get_settings
            if get_settings().enable_llm_conditional and getattr(node, "condition_hint", None):
                llm_bool, llm_branch, llm_conf = await self._try_llm_conditional(node, context)
                if llm_bool is not None:
                    if run_id:
                        try:
                            from agentportcore.engine.application.deps import event_bus
                            await event_bus.publish(
                                run_id,
                                "dag_llm_conditional_eval",
                                {
                                    "node_id": node.node_id,
                                    "condition_hint": getattr(node, "condition_hint", "")[:120],
                                    "branch": llm_branch,
                                    "confidence": llm_conf,
                                    "decision": "execute" if llm_bool else "skip",
                                },
                            )
                        except Exception as sse_exc:
                            self._logger.debug("LLMConditional SSE publish skipped: %s", sse_exc)
                    return llm_bool
        except Exception:
            pass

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

    async def _try_llm_conditional(self, node: DagNode, context: dict[str, Any]) -> tuple[bool | None, str | None, float]:
        """Phase 7 集成: 尝试用 LLM 条件求值器判断. 返回 (bool_result, branch, confidence).

        置信度不够或失败返回 (None, None, 0.0) 走传统引擎.
        """
        try:
            from agentportcore.engine.domain.dynamic.services.llm_conditional_evaluator import LLMConditionalEvaluator
            branches = getattr(node, "conditional_branches", None) or {
                "true": "execute",
                "false": "skip",
            }
            evaluator = LLMConditionalEvaluator(logger=self._logger)
            branch, conf = await evaluator.evaluate(
                condition_hint=getattr(node, "condition_hint", None),
                branches=branches,
                context=context,
            )
            if branch is None:
                return None, None, conf
            bool_result = branch.lower() in ("true", "execute", "run", "yes")
            return bool_result, branch, conf
        except Exception:
            return None, None, 0.0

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

class GroupChatExecutor:
    """多骨架共享对话历史的 Group Chat 执行器.

    与 DAG waves 的核心区别:
    - 所有参与者共享同一对话历史 (chat_history)
    - 每轮由 orchestrator (rule 或 llm) 选下一个 speaker
    - 支持多轮 (rounds), 最终由 primary 输出合成结果
    - 不依赖拓扑排序, 由 orchestrator 动态决定执行顺序
    """

    def __init__(self):
        self._logger = logging.getLogger("agentportcore.group_chat")

    async def execute(
        self,
        plan: Any,
        run_handler: Any,
        *,
        run_id: str | None = None,
        cancel_checker: Any = None,
    ) -> dict[str, Any]:
        from agentportcore.engine.application.deps import dag_state_repository, event_bus

        participants = getattr(plan, "group_chat_participants", [])
        rounds = getattr(plan, "group_chat_rounds", 3)
        orchestrator = getattr(plan, "group_chat_orchestrator", "rule")

        if not participants:
            return {}

        self._logger.info(
            "GroupChat start: participants=%s, rounds=%d, orchestrator=%s",
            participants, rounds, orchestrator,
        )

        chat_history: list[dict[str, str]] = []
        results: dict[str, Any] = {}
        last_speaker: str | None = None

        for round_idx in range(rounds):
            if cancel_checker and await cancel_checker():
                self._logger.info("GroupChat cancelled at round %d", round_idx)
                break

            speaker = await self._pick_speaker(
                run_id, participants, round_idx, last_speaker, orchestrator, chat_history,
            )
            if speaker is None:
                break

            if run_id:
                await event_bus.publish(
                    run_id,
                    "group_chat_speaker",
                    {
                        "round": round_idx,
                        "speaker": speaker,
                        "orchestrator": orchestrator,
                        "total_rounds": rounds,
                    },
                )

            node_id = f"gc_{speaker}_r{round_idx}"
            self._logger.info("GroupChat round[%d]: speaker=%s (node=%s)", round_idx, speaker, node_id)

            if run_id:
                await dag_state_repository.persist_node_state(run_id, node_id, "running")

            fake_node = DagNode(
                node_id=node_id,
                agent_slug=speaker,
                description=f"GroupChat round {round_idx}: {speaker} speaks",
            )
            fake_node.status = "running"

            try:
                output = await run_handler(fake_node, {"chat_history": chat_history})
                from agentportcore.engine.domain.entities.task_result import task_result_to_text
                output_text = task_result_to_text(output)
                fake_node.status = "completed"
                fake_node.result = output
                chat_history.append({
                    "speaker": speaker,
                    "content": output_text,
                    "round": round_idx,
                })
                results[node_id] = output
                last_speaker = speaker
                if run_id:
                    await dag_state_repository.persist_node_state(
                        run_id, node_id, "completed",
                        output_preview=output_text[:500],
                    )
            except Exception as exc:
                fake_node.status = "failed"
                fake_node.error = str(exc)
                self._logger.error("GroupChat speaker %s failed: %s", speaker, exc)
                if run_id:
                    await dag_state_repository.persist_node_state(
                        run_id, node_id, "failed",
                        error=str(exc)[:1000],
                    )

        if run_id:
            await event_bus.publish(
                run_id,
                "group_chat_complete",
                {
                    "total_rounds": rounds,
                    "participants": participants,
                    "messages_count": len(chat_history),
                },
            )

        results["_group_chat_history"] = chat_history
        return results

    async def _pick_speaker(
        self,
        run_id: str | None,
        participants: list[str],
        round_idx: int,
        last_speaker: str | None,
        orchestrator: str,
        chat_history: list[dict[str, str]],
    ) -> str | None:
        """选择下一个 speaker.

        orchestrator='rule': round-robin (默认, 无 LLM 依赖)
        orchestrator='llm': LLM 动态决策 (无 LLM 时自动 fallback 到 rule)
        orchestrator='auto': 优先 llm, 失败回 rule
        """
        if not participants:
            return None

        if orchestrator == "rule":
            idx = round_idx % len(participants)
            candidate = participants[idx]
            if candidate == last_speaker and len(participants) > 1:
                idx = (idx + 1) % len(participants)
                candidate = participants[idx]
            return candidate

        if orchestrator in ("llm", "auto"):
            llm_pick = await self._pick_speaker_via_llm(
                participants, chat_history, round_idx, last_speaker
            )
            if llm_pick and llm_pick in participants and llm_pick != last_speaker:
                return llm_pick
            self._logger.debug(
                f"llm orchestrator fallback at round {round_idx}: "
                f"llm_pick={llm_pick}, last={last_speaker}"
            )

        idx = round_idx % len(participants)
        candidate = participants[idx]
        if candidate == last_speaker and len(participants) > 1:
            idx = (idx + 1) % len(participants)
            candidate = participants[idx]
        return candidate

    async def _pick_speaker_via_llm(
        self,
        participants: list[str],
        chat_history: list[dict[str, str]],
        round_idx: int,
        last_speaker: str | None,
    ) -> str | None:
        """通过 LLM 选择下一个 speaker. 无 LLM 或失败时返回 None."""
        try:
            from agentportcore.engine.application.deps import llm_client
        except Exception:
            self._logger.debug("no llm_client in deps, skip llm speaker pick")
            return None

        prompt_lines = [
            "You are the GroupChat orchestrator. Pick the NEXT agent who should speak.",
            f"Round: {round_idx}",
            f"Available participants: {', '.join(participants)}",
            f"Last speaker: {last_speaker or '(none)'}",
            "",
            "Recent chat:",
        ]
        for msg in chat_history[-6:]:
            speaker = msg.get("speaker", "?")
            content = str(msg.get("content", ""))[:200]
            prompt_lines.append(f"  [{speaker}] r{msg.get('round', '?')}: {content}")
        prompt_lines.append("")
        prompt_lines.append("Respond with ONLY the agent slug you pick, no other text.")

        prompt = chr(10).join(prompt_lines)

        try:
            import asyncio
            result = await asyncio.wait_for(
                llm_client.ainvoke(prompt),
                timeout=15.0,
            )
            if hasattr(result, "content"):
                _c = result.content
                if isinstance(_c, str):
                    text = _c.strip()
                elif isinstance(_c, list):
                    text = "".join(
                        b.get("text", "") if isinstance(b, dict) else str(b)
                        for b in _c
                    ).strip()
                else:
                    text = str(_c).strip()
            else:
                text = str(result).strip()
            text = text.split()[0].strip(".,()[]{}")
            return text if text in participants else None
        except Exception as exc:
            self._logger.debug(f"llm speaker pick failed: {exc}")
            return None

    # ── Phase 11: SupervisorLoop execute_wave_step ──────────────────
    async def execute_wave_step(
        self,
        *,
        dag_plan: Any,
        wave_index: int,
        blackboard: Any | None = None,
        ctx: dict[str, Any] | None = None,
    ) -> _WaveStepResult:
        """Phase 11: 单步执行 —— 针对指定 wave_index 的节点.

        返回 _WaveStepResult (Phase 11 新增 dataclass), 供主路径 dag_exec 调用.
        自动合并 Tier 1 → Tier 2 (Phase 13).
        """
        import time as _time

        ctx = ctx or {}
        plan = dag_plan
        node_map = getattr(plan, "node_map", {})
        waves = getattr(plan, "waves", []) or []
        total_waves = len(waves)

        node_results: list[Any] = []
        failed_count = 0
        completed_count = 0
        skipped_count = 0

        wave_nodes: list[Any] = []
        if waves and 0 <= wave_index < total_waves:
            for nid in waves[wave_index]:
                node = node_map.get(nid)
                if node is not None:
                    wave_nodes.append(node)

        if not wave_nodes and node_map:
            # Fallback: 所有 pending 节点
            wave_nodes = [n for n in node_map.values() if getattr(n, "status", "pending") in ("pending", "running")]

        start = _time.time()

        # Phase 17: CancelledError wave boundary 检查
        import asyncio as _asyncio
        try:
            _t = _asyncio.current_task()
            if _t is not None and _t.cancelled():
                self._logger.info("DagExecutorV2.execute_wave_step cancelled at wave boundary, wave_index=%d", wave_index)
                wave_result = type("_WaveStepResult", (), {
                    "wave_index": wave_index, "node_results": [],
                    "completed_count": 0, "failed_count": 0, "skipped_count": 0,
                    "elapsed_ms": (_time.time() - start) * 1000, "cancelled": True,
                })()
                return wave_result
        except RuntimeError:
            pass

        try:
            # Phase 28: Node Span 埋点 —— 每个 wave 内 node 执行前后创建 node 级 span
            _node_spans: list[tuple[str, Any]] = []
            try:
                from agentportcore.engine.infrastructure.observability.otel_tracer import Phase28SixLayerSpanBuilder
                _s = getattr(self, "_phase28_span_builder", None)
                if _s is None:
                    try:
                        from agentportcore.engine.config.settings import get_settings as _gs
                        _ss = _gs()
                        if getattr(_ss, "enable_otel_full_chain_trace", False):
                            _s = Phase28SixLayerSpanBuilder()
                            self._phase28_span_builder = _s
                    except Exception:
                        pass
                if _s is not None:
                    run_id = ctx.get("run_id") or ctx.get("session_id") or ""
                    for _node in wave_nodes:
                        _nid = getattr(_node, "node_id", "")
                        _agent = getattr(_node, "agent_slug", "")
                        _span = _s.start_node_span(
                            _nid, run_id=run_id, agent_slug=_agent, wave_index=wave_index,
                        )
                        if _span is not None:
                            _node_spans.append((_nid, _span))
            except Exception:
                _node_spans = []

            await self.execute_wave(wave_nodes, context=ctx)

            # Phase 28: 收尾 Node Span
            for _nid, _span in _node_spans:
                try:
                    _node_status = "pending"
                    _node_latency = 0.0
                    for _n in wave_nodes:
                        if getattr(_n, "node_id", "") == _nid:
                            _node_status = getattr(_n, "status", "pending")
                            _node_latency = float(getattr(_n, "latency_ms", 0) or 0)
                            break
                    if _s is not None:
                        _s.end_node_span(
                            _nid,
                            success=(_node_status == "success"),
                            latency_ms=_node_latency,
                            error=None if _node_status == "success" else _node_status,
                        )
                except Exception:
                    pass
        except _asyncio.CancelledError:
            self._logger.info("DagExecutorV2.execute_wave_step CancelledError caught wave_index=%d", wave_index)
            raise
        except Exception as exc:
            self._logger.warning("DagExecutorV2.execute_wave_step wave_index=%d error: %s", wave_index, exc)

        for node in wave_nodes:
            st = getattr(node, "status", "pending")
            result = type("_NodeResult", (), {
                "node_id": getattr(node, "node_id", ""),
                "status": st,
                "latency_ms": getattr(node, "latency_ms", 0),
                "error": getattr(node, "error", "") or getattr(node, "last_error", ""),
                "output": getattr(node, "output", None),
            })()
            node_results.append(result)
            if st == "completed" or st == "success":
                completed_count += 1
            elif st == "failed":
                failed_count += 1
            elif st == "skipped":
                skipped_count += 1

        # Phase 13: Tier 1 → Tier 2 merge
        merged_keys: list[str] = []
        if blackboard is not None and hasattr(blackboard, "merge_wave_to_run"):
            try:
                merged_keys = blackboard.merge_wave_to_run(wave_index)
            except Exception as exc:
                self._logger.debug("DagExecutorV2 wave merge skipped: %s", exc)

        # 检查是否完成所有 wave
        next_wave_ready = False
        if wave_index + 1 < total_waves:
            next_wave_ready = True
        else:
            remaining = [n for n in node_map.values() if getattr(n, "status", "pending") in ("pending", "running")]
            next_wave_ready = len(remaining) > 0

        completed = not next_wave_ready and failed_count == 0

        # ★ Phase 27: wave_execution → PostgreSQL 持久化 (fire-and-forget)
        try:
            _run_id = ctx.get("run_id") or ctx.get("session_id") or ""
            if _run_id:
                from agentportcore.engine.config.settings import get_settings as _gs2
                _ss2 = _gs2()
                if getattr(_ss2, "enable_reflection_database", False):
                    async def _pg_record_wave():
                        try:
                            from agentportcore.engine.domain.dynamic.services.reflection_database import (
                                ReflectionDatabase,
                            )
                            _rd = ReflectionDatabase(enabled=True, run_store_enabled=True, wave_store_enabled=True, vector_backend='pgvector')
                            await _rd.record_wave_execution(
                                run_id=str(_run_id), wave_index=wave_index, iteration=0,
                                node_results=[{
                                    "node_id": getattr(n, "node_id", str(n)),
                                    "status": getattr(n, "status", "unknown"),
                                    "latency_ms": getattr(n, "latency_ms", 0.0),
                                } for n in node_results],
                                completed_count=completed_count, failed_count=failed_count, skipped_count=skipped_count,
                                latency_ms=(_time.time() - start) * 1000,
                            )
                        except Exception:
                            pass
                    import asyncio as _asyncio2
                    _loop = _asyncio2.get_event_loop()
                    if _loop.is_running():
                        _loop.create_task(_pg_record_wave())
        except Exception:
            pass

        return _WaveStepResult(
            node_results=node_results,
            completed_count=completed_count,
            failed_count=failed_count,
            skipped_count=skipped_count,
            merged_blackboard_keys=merged_keys,
            wave_index=wave_index,
            total_waves=total_waves,
            completed=completed,
            next_wave_ready=next_wave_ready,
            elapsed_ms=(_time.time() - start) * 1000,
        )

    def _extract_compiled_wave_optimization(self, session: Any) -> dict:
        """Phase 19: 从 DagSession 中提取 PlanCompiler WaveBalancer/CostEstimator 优化结果."""
        plan = getattr(session, 'dag_plan', None)
        if plan is None:
            return {}

        compiled = getattr(plan, 'compiled_plan', None) or getattr(session, 'compiled_plan', None)
        if compiled is None:
            return {}

        try:
            opt_report = getattr(compiled, 'optimization', None) or {}
            waves_data = getattr(compiled, 'waves', []) or []
            wave_idx = getattr(self, '_current_wave_index', 0)

            current_opt = {}
            if opt_report:
                current_opt = {
                    'balanced_parallelism': getattr(opt_report, 'balanced_parallelism', None),
                    'estimated_cost_usd': getattr(opt_report, 'estimated_cost_usd', None),
                    'estimated_total_latency_ms': getattr(opt_report, 'estimated_total_latency_ms', None),
                    'latency_reduction_pct': getattr(opt_report, 'latency_reduction_pct', None),
                }

            if wave_idx < len(waves_data):
                wave_compiled = waves_data[wave_idx]
                if wave_compiled:
                    current_opt['wave_parallelism'] = getattr(wave_compiled, 'parallelism', None)
                    current_opt['wave_cost_estimate'] = getattr(wave_compiled, 'cost_estimate', None)
            return current_opt
        except Exception:
            return {}

    def _apply_chaos_injection(self, node: Any, session: Any, context: dict) -> dict | None:
        """Phase 23 A: DagChaosRunner 故障注入 —— 仅在 enable_dag_chaos=True 时生效.

        故障场景来源优先级:
          1. context['chaos_runner']  (外部已构建, CI/CD 测试专用)
          2. context['chaos_scenarios']  (dict 列表, 动态注入)
          3. 空 runner —— 无故障, 直接返回 None
        """
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if settings is None or not getattr(settings, 'enable_dag_chaos', False):
                return None
        except Exception:
            return None

        try:
            from agentportcore.engine.domain.dynamic.services.chaos_and_cost import (
                DagChaosRunner,
                FaultScenario,
            )

            existing = context.get('chaos_runner')
            if existing is not None and isinstance(existing, DagChaosRunner):
                runner = existing
            else:
                runner = DagChaosRunner()
                scenarios = context.get('chaos_scenarios') or []
                for sc in scenarios:
                    if isinstance(sc, FaultScenario):
                        runner.add_fault(sc)
                    elif isinstance(sc, dict):
                        try:
                            runner.add_fault(FaultScenario(**sc))
                        except Exception:
                            pass

            iteration = int(context.get('iteration', 0) or 0)
            node_id = getattr(node, 'node_id', '') or context.get('node_id', '')

            if runner.should_fail_node(node_id, iteration):
                return {
                    'status': 'failed',
                    'error': f'chaos_injected: DagChaosRunner iteration={iteration}',
                }
            delay_ms = runner.get_delay(node_id, iteration)
            if delay_ms > 0:
                import time as _time
                try:
                    _time.sleep(delay_ms / 1000.0)
                except Exception:
                    pass
        except Exception:
            pass
        return None