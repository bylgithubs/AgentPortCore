"""主骨架调度器 (MainSkeletonRunner).

主运行路径专属: 加载 MainWorkflowBuilder 构建的固定 FlowDefinition 骨架,
按骨架 node_order 驱动节点 handler, handler 绑定固定 node_id
(trigger/plan/security_gate/approval/execute/closure).

不复用自定义 Flow 的 FlowRunUseCase: 后者契约不同 (自带四层门禁、
记忆固化、flow_* 终态事件), 与主路径 execute_run 外层已完成的职责重复.
本调度器只承担骨架调度外壳, 节点业务逻辑复用 run_executor 中已验证的实现,
保证主路径运行时行为与原内联编排逐段一致.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentportcore.engine.domain.value_objects.run_context import RunContext


class _ShortCircuit(Exception):
    """handler 内部的正常提前返回信号 (too_vague / cancel_before_exec / approval_rejected)."""

    def __init__(self, final_output: str, dag_run_result: dict[str, Any] | None) -> None:
        super().__init__("skeleton short-circuit")
        self.final_output = final_output
        self.dag_run_result = dag_run_result


class MainSkeletonRunner:
    def __init__(
        self,
        *,
        run: Any,
        run_id: str,
        plan_type: str,
        agent_context: dict,
        ctx: "RunContext",
    ) -> None:
        self.run_obj = run
        self.run_id = run_id
        self.plan_type = plan_type
        self.ctx = ctx
        self.agent_context = dict(agent_context)
        self._flow = None

        self.dag_span: Any = None
        self.plan_data: dict = {}
        self.complexity_level: str = "L3"
        self.primary_agent: str = ""
        self.sub_agents: Any = None
        self.need_verify: bool = False
        self.dag_plan: Any = None
        self.dag_results: dict[str, Any] | None = None
        self.plan_source: str = "fixed_template"
        self.user_query: str = ""
        self.final_output: str = ""
        self.sla_degraded: bool = False
        self.qg_violations: list[str] = []
        self.quality_degraded: bool = False
        self._gate_risk_level: str = "LOW"

    # ------------------------------------------------------------------
    # 调度主循环
    # ------------------------------------------------------------------
    async def run(self) -> tuple[str, dict[str, Any] | None]:
        from agentportcore.engine.application import deps
        from agentportcore.engine.application.use_cases import run_executor as _re

        self._flow = deps.get_main_workflow()
        if self._flow is None:
            raise RuntimeError("main workflow skeleton is not available; deps.get_main_workflow() returned None")

        self._init_state()

        self.dag_span = _re.tracer.start_span(
            f"dag_plan.{self.plan_type}",
            attributes={
                "plan_type": self.plan_type,
                "complexity_level": self.complexity_level,
                "primary_agent": self.primary_agent,
                "verify_phase": self.need_verify,
            },
        )
        try:
            for node_id in self._skeleton_order():
                await self._publish_node_event("wf.node_started", node_id, _re)
                try:
                    await self._dispatch(node_id, _re)
                except _ShortCircuit as sc:
                    await self._publish_node_event("wf.node_completed", node_id, _re)
                    return sc.final_output, sc.dag_run_result
                await self._publish_node_event("wf.node_completed", node_id, _re)

            dag_run_result = _re._build_dag_run_result(
                run=self.run_obj,
                dag_plan=self.dag_plan,
                dag_results=self.dag_results,
                user_query=self.user_query,
                success=True,
            )
            if dag_run_result is not None and self.sla_degraded:
                dag_run_result["degraded"] = True
            return self.final_output, dag_run_result
        except _ShortCircuit as sc:
            return sc.final_output, sc.dag_run_result
        except Exception as exc:
            self.dag_span.record_exception(exc)
            if self.dag_plan is not None:
                try:
                    failed_dag_run_result = _re._build_dag_run_result(
                        run=self.run_obj,
                        dag_plan=self.dag_plan,
                        dag_results=self.dag_results,
                        user_query=self.user_query,
                        success=False,
                    )
                    setattr(exc, "dag_run_result", failed_dag_run_result)
                except Exception as _build_exc:
                    _re.logger.debug(f"build failed dag_run_result skipped: {_build_exc}")
            raise
        finally:
            self.dag_span.end()
            _re.tracer.end_span(self.dag_span)

    def _skeleton_order(self) -> list[str]:
        order = list(self._flow.node_order())
        handlers = {
            "trigger",
            "plan",
            "security_gate",
            "approval",
            "execute",
            "closure",
        }
        return [nid for nid in order if nid in handlers]

    async def _dispatch(self, node_id: str, _re: Any) -> None:
        if node_id == "trigger":
            await self._handle_trigger(_re)
        elif node_id == "plan":
            await self._handle_plan(_re)
        elif node_id == "security_gate":
            await self._handle_security_gate(_re)
        elif node_id == "approval":
            await self._handle_approval(_re)
        elif node_id == "execute":
            await self._handle_execute(_re)
        elif node_id == "closure":
            await self._handle_closure(_re)

    async def _publish_node_event(self, event: str, node_id: str, _re: Any) -> None:
        try:
            await _re.event_bus.publish(
                self.run_id,
                event,
                {"node_id": node_id, "flow_id": self._flow.flow_id},
                namespace="wf",
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 状态初始化 (原 _execute_dag_plan 函数头, try 块外)
    # ------------------------------------------------------------------
    def _init_state(self) -> None:
        self.plan_data = self.run_obj.plan_data or {}
        self.complexity_level = self.plan_data.get("complexity_level", "L3")
        self.primary_agent = self.plan_data.get("primary_agent", self.run_obj.agent_slug)
        self.sub_agents = self.plan_data.get("sub_agents")
        self.need_verify = self.plan_data.get("need_verify", self.plan_type == "full_orchestration")

        self.agent_context.setdefault("user_query", self.plan_data.get("user_query", "") or (self.run_obj.input_payload or {}).get("message", ""))
        self.agent_context.setdefault("complexity_level", self.complexity_level)
        self.agent_context.setdefault("primary_agent", self.primary_agent)

        self.dag_plan = None
        self.dag_results = None
        self.user_query = self.plan_data.get("user_query", "") or (self.run_obj.input_payload or {}).get("message", "")

    # ------------------------------------------------------------------
    # 节点 handler
    # ------------------------------------------------------------------
    async def _handle_trigger(self, _re: Any) -> None:
        # 四层安全门禁已由 execute_run 外层 verify_four_layer_gate 完成;
        # 骨架 trigger 节点在此仅作占位, 不重复门禁, 保持主路径行为一致.
        try:
            self.dag_span.set_attribute("skeleton_flow_id", self._flow.flow_id)
        except Exception:
            pass

    async def _handle_plan(self, _re: Any) -> None:
        # 规划前预处理: 模糊需求澄清 (ambiguous 自主补全) + 复杂度感知模型路由
        try:
            from agentportcore.engine.orchestrator.clarify import QueryClarityDetector
            from agentportcore.engine.planning.model_router import ModelRouter

            _clarity = await QueryClarityDetector().detect_async(self.user_query)
            _re.metrics.incr(
                "agentportcore_clarification_triggered",
                labels={"level": _clarity.level},
            )
            self.agent_context["query_clarity"] = {
                "level": _clarity.level,
                "score": _clarity.score,
                "clarified_query": _clarity.clarified_query,
            }
            if _clarity.level == "ambiguous" and _clarity.clarified_query:
                self.user_query = _clarity.clarified_query
                self.plan_data["user_query"] = self.user_query
                self.agent_context["user_query"] = self.user_query
                _re.logger.info(f"[clarify] query auto-completed (score={_clarity.score:.2f})")
            elif _clarity.level == "too_vague":
                _re.logger.warning(
                    f"[clarify] query too vague (score={_clarity.score:.2f}), "
                    f"returning clarification questions"
                )
            try:
                await _re.event_bus.publish(
                    self.run_id,
                    "query_clarity",
                    {
                        "level": _clarity.level,
                        "score": _clarity.score,
                        "suggested_questions": _clarity.suggested_questions,
                        "clarified_query": _clarity.clarified_query,
                        "clarification_required": _clarity.level == "too_vague",
                    },
                )
            except Exception:
                pass
            if _clarity.level == "too_vague":
                _clarification_questions = _clarity.suggested_questions or [
                    "请告诉我你具体需要什么帮助？"
                ]
                _clarification_text = (
                    "为了更准确地帮你，请先澄清以下问题：\n"
                    + "\n".join(f"- {q}" for q in _clarification_questions)
                )
                try:
                    await _re.event_bus.publish(
                        self.run_id,
                        "assistant_message",
                        {"content": _clarification_text, "role": "assistant"},
                    )
                except Exception:
                    pass
                raise _ShortCircuit(_clarification_text, None)

            _route_cfg = await ModelRouter().route(self.complexity_level)
            self.agent_context["model_route"] = _route_cfg
            self.plan_data["model_route"] = _route_cfg
            if _route_cfg.get("model"):
                self.agent_context.setdefault("model", _route_cfg["model"])
                self.agent_context.setdefault(
                    "temperature",
                    _route_cfg.get("temperature", 0.1),
                )
        except _ShortCircuit:
            raise
        except Exception as _pre_exc:
            _re.logger.debug(f"[pre-plan] clarify/model_router skipped: {_pre_exc}")

        try:
            _sla_sec = self.plan_data.get("sla_timeout_seconds")
            _sla_timeout_ms = (
                float(_sla_sec) * 1000
                if isinstance(_sla_sec, (int, float)) and _sla_sec > 0
                else None
            )
            tiered_result = await _re.build_plan_tiered(
                user_query=self.user_query,
                complexity_level=self.complexity_level,
                plan_type=self.plan_type,
                primary_agent=self.primary_agent,
                sub_agents=self.sub_agents,
                need_verify=self.need_verify,
                plan_memory_match_enabled=self.plan_data.get("plan_memory_match_enabled", True),
                fixed_template_enabled=self.plan_data.get("fixed_template_enabled", True),
                strict_compile=self.plan_data.get("strict_compile", True),
                sla_timeout_ms=_sla_timeout_ms,
                complexity_confidence=self.plan_data.get("complexity_confidence"),
            )
        except Exception as compile_exc:
            _re.logger.error(f"[Plan] strict compilation failed, escalating: {compile_exc}")
            await _re.event_bus.publish(
                self.run_id,
                "plan_compilation_failed",
                {"error": str(compile_exc), "phase": "plan_strict_compile"},
            )
            raise
        self.dag_plan = tiered_result["plan"]
        self.plan_source = tiered_result.get("source", "fixed_template")
        self.plan_data["plan_source"] = self.plan_source
        self.plan_data["matched_plan_id"] = tiered_result.get("matched_plan_id")
        self.plan_data["similarity"] = tiered_result.get("similarity")

        _nodes = self.dag_plan.nodes if self.dag_plan is not None else []
        _waves = self.dag_plan.waves if self.dag_plan is not None else []
        _verify_node_id = (
            self.dag_plan.verify_node.node_id
            if (self.dag_plan is not None and self.dag_plan.verify_node)
            else None
        )
        self.dag_span.set_attribute("node_count", len(_nodes))
        self.dag_span.set_attribute("wave_count", len(_waves))
        self.dag_span.set_attribute("plan_source", self.plan_source)
        self.dag_span.add_event("dag_plan_built", {"nodes": len(_nodes), "waves": len(_waves), "source": self.plan_source})

        try:
            await _re.event_bus.publish(
                self.run_id,
                "dag_plan_built",
                {
                    "plan_type": self.plan_type,
                    "complexity_level": self.complexity_level,
                    "complexity_confidence": self.plan_data.get("complexity_confidence", 0.5),
                    "complexity_source": self.plan_data.get("complexity_source", "heuristic"),
                    "total_waves": len(_waves),
                    "total_nodes": len(_nodes),
                    "verify_node": _verify_node_id,
                    "primary_agent": self.primary_agent,
                    "planner_source": getattr(self.dag_plan, "planner_source", None),
                    "planner_reasoning": getattr(self.dag_plan, "planner_reasoning", None),
                    "build_strategy": getattr(self.dag_plan, "build_strategy", None),
                    "baseline_plan_id": getattr(self.dag_plan, "baseline_plan_id", None),
                    "baseline_similarity": getattr(self.dag_plan, "baseline_similarity", None),
                    "plan_source": self.plan_source,
                    "matched_plan_id": tiered_result.get("matched_plan_id"),
                    "similarity": tiered_result.get("similarity"),
                    "compile_warnings": tiered_result.get("compile_warnings", []),
                    "compile_errors": tiered_result.get("compile_errors", []),
                },
            )
        except Exception:
            pass

        for _cw in tiered_result.get("compile_warnings", []) or []:
            _cw_type = str(_cw).split(":", 1)[0].strip() or "unknown"
            _re.metrics.incr(
                "agentportcore_plan_compile_warnings_total",
                labels={"type": _cw_type[:60]},
            )

        if self.ctx.is_cancelled():
            self.dag_span.set_attribute("cancelled_before_exec", True)
            raise _ShortCircuit("", None)

    async def _handle_security_gate(self, _re: Any) -> None:
        # Phase 2 (Workflow-Led): 外壳节点 security_gate + approval
        from agentportcore.engine.domain.dynamic.services.workflow_nodes import (
            approval_node,
            security_gate_node,
        )

        gate_result = await security_gate_node(run_id=self.run_id, dag_plan=self.dag_plan)
        try:
            await _re.event_bus.publish(
                self.run_id,
                "wf.security_gate",
                gate_result.to_dict(),
                namespace="wf",
            )
        except Exception:
            pass
        self.dag_span.set_attribute("risk_level", gate_result.risk_level)
        self._gate_risk_level = gate_result.risk_level

    async def _handle_approval(self, _re: Any) -> None:
        from agentportcore.engine.domain.dynamic.services.workflow_nodes import (
            approval_node,
        )

        risk_level = getattr(self, "_gate_risk_level", "LOW")
        approval_result = await approval_node(
            run_id=self.run_id,
            risk_level=risk_level,
            requester_uid=str(getattr(self.run_obj, "uid", "system")),
        )
        try:
            await _re.event_bus.publish(
                self.run_id,
                "wf.approval",
                approval_result.to_dict(),
                namespace="wf",
            )
        except Exception:
            pass
        if approval_result.status != "approved":
            _re.logger.warning(
                f"[run_executor] run={self.run_id} approval rejected (risk={risk_level})"
            )
            await _re.event_bus.publish(
                self.run_id,
                "run_failed",
                {"error": f"Approval rejected: {approval_result.comment}", "risk_level": risk_level},
                namespace="wf",
            )
            raise _ShortCircuit(
                f"[error] Approval rejected: risk_level={risk_level}, comment={approval_result.comment}",
                None,
            )

    async def _handle_execute(self, _re: Any) -> None:
        # Phase 2 (Workflow-Led): SLA 守护节点启动
        from agentportcore.engine.domain.dynamic.services.sla_monitor import (
            SlaConfig,
            SlaMonitor,
            register_sla_monitor,
        )

        sla_timeout = self.plan_data.get("sla_timeout_seconds")
        sla_deadline = self.plan_data.get("sla_deadline")
        if sla_timeout or sla_deadline:
            sla_config = SlaConfig(
                deadline=sla_deadline,
                timeout_seconds=sla_timeout,
                on_timeout=self.plan_data.get("sla_on_timeout", "degrade"),
            )
            sla_monitor = SlaMonitor(run_id=self.run_id, sla_config=sla_config)
            register_sla_monitor(self.run_id, sla_monitor)
            await sla_monitor.start()
            try:
                await _re.event_bus.publish(
                    self.run_id,
                    "wf.sla.started",
                    {"timeout_seconds": sla_timeout, "deadline": sla_deadline},
                    namespace="wf",
                )
            except Exception:
                pass

        # Phase 10: Federation Plan 自动路由
        _fed_handled = False
        try:
            from agentportcore.engine.config.settings import get_settings as _fed_gs
            _fed_settings = _fed_gs()
            if _fed_settings.enable_federated_plan_coordination:
                _fed_candidate_nodes = [
                    n for n in self.dag_plan.nodes
                    if getattr(n, "routing_metadata", None) and n.routing_metadata.get("candidate_engines")
                ]
                _fed_candidate_count = len(_fed_candidate_nodes)
                if _fed_candidate_count > 0:
                    self.dag_span.set_attribute("federation_candidate_nodes", _fed_candidate_count)
                    try:
                        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import (
                            FederationPlanDispatcher,
                        )
                        _fed_dispatcher = FederationPlanDispatcher()
                        _fed_result = await _fed_dispatcher.execute_distributed_plan(
                            self.dag_plan, self.run_id, self.agent_context
                        )
                        self.dag_span.set_attribute("federation_mode", True)
                        self.dag_span.set_attribute("federation_result", str(_fed_result))
                        await _re.event_bus.publish(self.run_id, "federation_plan_dispatched", {
                            "federated": True,
                            "candidate_nodes": _fed_candidate_count,
                        })
                        _fed_handled = True
                    except Exception as _fed_exc:
                        _re.logger.warning(f"[FederationPlan] auto-routing skipped, local fallback: {_fed_exc}")
        except Exception as _fed_outer:
            _re.logger.debug(f"[FederationPlan] hook not available: {_fed_outer}")

        if _fed_handled:
            self.final_output = self.dag_plan.get("federated_output") if isinstance(self.dag_plan, dict) else getattr(self.dag_plan, "federated_output", None)
            self.final_output = self.final_output or "[FederationPlan] distributed execution completed (local fallback empty)"
            self.dag_results = None
            return

        if self.plan_source == "swarm":
            # tier3 兜底: 模板未命中/不适用 → 委托 Swarm 动态编排。
            # 仍复用融合外壳: security_gate/approval 已在前面串接,
            # quality_gate/closure 在后面共享执行 (仅 execute 阶段交给 Swarm)。
            self.final_output, self.dag_results = await _re._execute_swarm_fused(
                run=self.run_obj,
                run_id=self.run_id,
                user_query=self.user_query,
                agent_context=self.agent_context,
                ctx=self.ctx,
                dag_span=self.dag_span,
            )
        else:
            for n in self.dag_plan.nodes:
                await _re.dag_state_repository.persist_node_state(self.run_id, n.node_id, "pending")

            async def _dag_run_handler(node: Any, inputs: dict) -> "Any":
                await _re.dag_state_repository.persist_node_state(self.run_id, node.node_id, "running")
                return await _re.run_dag_node(
                    run_id=self.run_id,
                    node=node,
                    agent_context=self.agent_context,
                    inputs=inputs,
                    thread_id=f"{self.run_obj.conversation_thread_id}:dag:{node.node_id}"
                    if self.run_obj.conversation_thread_id
                    else f"dag:{node.node_id}",
                    uid=self.run_obj.uid,
                )

            self.dag_results = await _re.execute_dag_with_replan(
                run_id=self.run_id,
                plan=self.dag_plan,
                run_handler=_dag_run_handler,
                cancel_checker=lambda: self.ctx.is_cancelled(),
                agent_context={
                    **self.agent_context,
                    "user_query": self.plan_data.get("user_query", ""),
                    "instance_candidates": self.plan_data.get("instance_candidates"),
                    "complexity_level": self.complexity_level,
                    "primary_agent": self.primary_agent,
                    "uid": self.run_obj.uid,
                },
            )

            self.final_output = await _re._stream_summarize_results(
                run_id=self.run_id,
                user_query=self.user_query,
                node_results=self.dag_results or {},
                ctx=self.ctx,
            )

            if self.dag_plan.verify_node and self.dag_plan.verify_node.status == "completed":
                verify_result = self.dag_plan.verify_node.result or {}
                await _re.event_bus.publish(self.run_id, "verify_result", verify_result)

            self.dag_span.set_attribute("completed_node_count", len(self.dag_results or {}))

            try:
                await _re._record_dag_outcome_post_hooks(
                    dag_plan=self.dag_plan,
                    dag_results=self.dag_results,
                    run=self.run_obj,
                    plan_data=self.plan_data,
                    run_id=self.run_id,
                    dag_span=self.dag_span,
                )
            except Exception as _hook_exc:
                _re.logger.debug(f"[post-hooks] skipped: {_hook_exc}")

        # 交付前质量门控 (六维: completeness/relevance/format/safety/no_hallucination/token_budget)
        # 不通过时带着 qg_reasons 重新 synthesis 针对性修复, 最多 qg_max_iterations 次;
        # 达上限则标记 quality_degraded, 返回原始工具结果拼接 (而非坏答案).
        self.qg_violations = []
        self.quality_degraded = False
        try:
            from agentportcore.engine.planning.quality_gate import (
                _load_quality_gate_config,
                quality_gate_check,
            )

            qg_plan = {
                "tasks": [
                    {"task_id": n.node_id, "depends_on": list(getattr(n, "depends_on", []) or [])}
                    for n in (self.dag_plan.nodes if self.dag_plan else [])
                ],
                "synthesis_task_id": None,
            }
            try:
                qg_max_iterations = int(
                    _load_quality_gate_config().get("max_iterations", 5)
                )
            except Exception:
                qg_max_iterations = 3
            qg_max_iterations = max(1, min(qg_max_iterations, 5))

            _node_recursion_exceeded = False
            for _nr_val in (self.dag_results or {}).values():
                _nr_meta = getattr(_nr_val, "metadata", None)
                if isinstance(_nr_meta, dict) and _nr_meta.get("recursion_exceeded"):
                    _node_recursion_exceeded = True
                    break

            for qg_iter in range(qg_max_iterations):
                if _node_recursion_exceeded:
                    self.quality_degraded = True
                    self.qg_violations = [
                        "[quality_gate] node reached recursion limit, output truncated; skipping repair retries"
                    ]
                    _re.logger.warning(
                        f"[quality_gate] run={self.run_id} node recursion exceeded, "
                        f"skipping repair retries (degraded)"
                    )
                    try:
                        await _re.event_bus.publish(
                            self.run_id,
                            "quality_gate_not_passed",
                            {"reasons": ["node recursion limit exceeded"], "degraded": True},
                        )
                    except Exception:
                        pass
                    _re.metrics.incr(
                        "agentportcore_quality_gate_not_passed_total",
                        labels={"reason": "node_recursion_limit"},
                    )
                    break
                if self.plan_source == "swarm":
                    qg_passed = bool((self.final_output or "").strip())
                    qg_reasons = [] if qg_passed else ["swarm produced empty output"]
                    if qg_passed:
                        _re.logger.info(
                            f"[quality_gate] run={self.run_id} swarm path: "
                            f"DAG structure gate skipped (output_len={len(self.final_output or '')})"
                        )
                        break
                    self.quality_degraded = True
                    self.qg_violations = [f"[quality_gate] {r}" for r in qg_reasons]
                    _re.logger.warning(
                        f"[quality_gate] run={self.run_id} swarm produced empty output, degraded"
                    )
                    try:
                        await _re.event_bus.publish(
                            self.run_id, "quality_gate_not_passed",
                            {"reasons": qg_reasons, "degraded": True},
                        )
                    except Exception:
                        pass
                    for _r in qg_reasons:
                        _re.metrics.incr(
                            "agentportcore_quality_gate_not_passed_total",
                            labels={"reason": str(_r)[:80]},
                        )
                    break
                qg_state = {
                    "run_id": self.run_id,
                    "final_answer": self.final_output or "",
                    "iteration": qg_iter,
                    "resource_conflicts": [],
                }
                qg_passed, qg_reasons = quality_gate_check(
                    state=qg_state,
                    plan=qg_plan,
                    task_results=self.dag_results or {},
                )
                if qg_passed:
                    break
                if qg_iter < qg_max_iterations - 1:
                    _re.logger.warning(
                        f"[quality_gate] run={self.run_id} iter={qg_iter} not passed, "
                        f"repairing: {qg_reasons}"
                    )
                    try:
                        self.final_output = await _re._stream_summarize_results(
                            run_id=self.run_id,
                            user_query=self.user_query,
                            node_results=self.dag_results or {},
                            ctx=self.ctx,
                            repair_hints=qg_reasons,
                            current_answer=self.final_output,
                        )
                    except Exception as _repair_exc:
                        _re.logger.debug(
                            f"[quality_gate] repair synthesis failed: {_repair_exc}"
                        )
                        break
                    continue
                # 达上限: 标记 quality_degraded, 返回原始工具结果拼接 (而非坏答案)
                self.quality_degraded = True
                self.qg_violations = [f"[quality_gate] {r}" for r in qg_reasons]
                _re.logger.warning(
                    f"[quality_gate] run={self.run_id} max iterations reached, "
                    f"quality_degraded: {qg_reasons}"
                )
                try:
                    await _re.event_bus.publish(
                        self.run_id,
                        "quality_gate_not_passed",
                        {"reasons": qg_reasons, "degraded": True},
                    )
                except Exception:
                    pass
                for _r in qg_reasons:
                    _re.metrics.incr(
                        "agentportcore_quality_gate_not_passed_total",
                        labels={"reason": str(_r)[:80]},
                    )
                try:
                    _degraded_out = await _re._produce_degraded_output(
                        run=self.run_obj,
                        run_id=self.run_id,
                        user_query=self.user_query,
                        dag_results=self.dag_results,
                        primary_agent=self.primary_agent,
                        agent_context=self.agent_context,
                    )
                    if _degraded_out and _degraded_out.strip():
                        self.final_output = _degraded_out
                except Exception:
                    pass
                break
        except Exception as _qg_exc:
            _re.logger.debug(f"[quality_gate] check skipped: {_qg_exc}")

    async def _handle_closure(self, _re: Any) -> None:
        # Phase 2 (Workflow-Led): 合规闭环节点
        self.sla_degraded = False
        try:
            from agentportcore.engine.domain.dynamic.services.sla_monitor import (
                get_sla_monitor,
            )
            from agentportcore.engine.domain.dynamic.services.workflow_nodes import (
                closure_node,
            )

            _sla_mon = get_sla_monitor(self.run_id)
            self.sla_degraded = bool(_sla_mon and getattr(_sla_mon, "degraded", False))
            was_cancelled = self.ctx.is_cancelled()

            if self.sla_degraded:
                # SLA degrade: 复用已完成节点部分结果产出降级输出, 标记 completed + degraded (非失败终态)
                run_status_for_closure = "completed"
                closure_violations = list(self.qg_violations)
                if not (self.final_output and self.final_output.strip()):
                    self.final_output = await _re._produce_degraded_output(
                        run=self.run_obj,
                        run_id=self.run_id,
                        user_query=self.user_query,
                        dag_results=self.dag_results,
                        primary_agent=self.primary_agent,
                        agent_context=self.agent_context,
                    )
            elif was_cancelled:
                run_status_for_closure = "sla_timeout"
                closure_violations = list(self.qg_violations)
                closure_violations.append("SLA timeout exceeded")
            else:
                run_status_for_closure = "completed"
                closure_violations = list(self.qg_violations)

            compliance = await closure_node(
                run_id=self.run_id,
                run_status=run_status_for_closure,
                final_output=self.final_output,
                compliance_violations=closure_violations or None,
                degraded=self.sla_degraded or self.quality_degraded,
            )
            await _re.event_bus.publish(
                self.run_id,
                "wf.closure",
                compliance.to_dict(),
                namespace="wf",
            )
        except Exception as _closure_exc:
            _re.logger.debug(f"[closure] skipped: {_closure_exc}")