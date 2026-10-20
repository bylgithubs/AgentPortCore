"""EngineOrchestrator — Layer 2 Application Facade 真正的统一编排入口。

三层六边形架构的 Layer 2 核心:
  - 持有 Stable CoreFacade (稳定域 5 端口组)
  - 持有 DynamicPortBundle (动态域 4 端口组)
  - 串联完整 run 链路: Permission RBAC → Quota 多维度 → Planning.build_graph
    → Planning.execute_plan (LangGraph Wave 并行) → Intervention.evaluate(level="all")
    → DataModel.save
  - 硬边界: Adapter 层只能 import 此类；此类只能 import contracts 层的 Protocol
    和 domain/stable.get_core_facade + domain/dynamic.get_dynamic_bundle

RunRequest / RunResponse 采用 dataclass，不依赖 contracts.run 已有的定义
(避免与老四层架构的 run.py DTO 冲突)。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from agenthexcore.engine.domain.dynamic import DynamicPortBundle, get_dynamic_bundle
from agenthexcore.engine.domain.stable import CoreFacade, get_core_facade


@dataclass
class RunRequest:
    user_input: str
    subject: str = "anonymous"
    available_agents: list[dict[str, Any]] = field(default_factory=lambda: [{"slug": "default_agent"}])
    session_id: str | None = None
    enable_human_review: bool = True
    eval_level: str = "all"


@dataclass
class RunResponse:
    session_id: str
    permission_allowed: bool
    quota_status: dict[str, bool]
    waves_count: int
    node_count: int
    failed_node_count: int
    eval_score: float
    eval_status: str
    human_review_ticket: str | None
    human_review_status: str
    data_model_saved: bool
    duration_ms: float
    governance_results: list[dict[str, Any]] = field(default_factory=list)
    execution_trace: dict[str, Any] = field(default_factory=dict)


class EngineOrchestrator:
    """三层六边形 Application Facade — 稳定域 + 动态域双核心统一编排。"""

    def __init__(
        self,
        stable: CoreFacade | None = None,
        dynamic: DynamicPortBundle | None = None,
        cb_redis_url: str | None = None,
        clock: Any | None = None,
    ) -> None:
        if stable is not None:
            self.stable = stable
        elif clock is not None:
            from agenthexcore.engine.domain.stable.services.core_facade_impl import CoreFacade

            self.stable = CoreFacade(clock=clock)
        else:
            self.stable = get_core_facade()
        self.dynamic = dynamic if dynamic is not None else get_dynamic_bundle()

        try:
            from agenthexcore.engine.domain.stable.services.aaif_governance import (
                AAIFGovernanceDefault,
            )

            self._aaif = AAIFGovernanceDefault()
        except Exception:
            self._aaif = None

        try:
            from agenthexcore.engine.domain.dynamic.services.circuit_breaker_store import (
                CircuitBreakerStateStore,
            )

            self._cb_store = CircuitBreakerStateStore(redis_url=cb_redis_url)
        except Exception:
            self._cb_store = None

        self._inject_cb_store_to_intervention()

        try:
            from agenthexcore.contracts.observability.metrics import ensure_metrics

            self._metrics = ensure_metrics()
        except Exception:
            self._metrics = {"counters": {}, "gauges": {}, "histograms": {}}

    def _inject_cb_store_to_intervention(self) -> None:
        if self._cb_store is None or not self._cb_store.is_redis_available:
            return
        bundle = self.dynamic
        if hasattr(bundle, "intervention") and hasattr(bundle.intervention, "_cb_store"):
            bundle.intervention._cb_store = self._cb_store

    async def run(self, req: RunRequest) -> RunResponse:
        t0 = time.time()
        session_id = req.session_id or f"sess_{int(time.time() * 1000)}"

        counters = self._metrics.get("counters", {})
        histograms = self._metrics.get("histograms", {})
        gauges = self._metrics.get("gauges", {})

        if counters.get("runs_total"):
            counters["runs_total"].labels(subject=req.subject, status="started").inc()

        # Step 0: AAIF 治理检查（规则引擎 — 零外部依赖）
        governance_results: list[dict[str, Any]] = []
        if self._aaif is not None:
            run_ctx: dict[str, Any] = {
                "owner": req.subject,
                "authorized_agents": [
                    a.get("slug", "") if isinstance(a, dict) else getattr(a, "slug", "")
                    for a in req.available_agents
                ],
                "description": req.user_input,
            }
            governance_results = [
                r.to_dict() for r in self._aaif.run_all_checks(run_ctx, req.subject)
            ]
            if counters.get("aaif_checks_total"):
                for g in governance_results:
                    counters["aaif_checks_total"].labels(
                        checkpoint=g.get("check", "unknown"),
                        result="pass" if g.get("passed") else "fail",
                        severity=g.get("severity", "info"),
                    ).inc()

        # Step 1: Permission RBAC
        permission_allowed = self.stable.permission.check(
            req.subject, "execute", "all"
        )

        # Step 2: Quota 多维度检查
        quota_status = await self.stable.quota.check_multi_dimension(
            req.subject,
            tokens=max(1, len(req.user_input) * 2),
            calls=1,
            concurrency=1,
        )

        if not quota_status["overall"]:
            _final_status = "quota_exceeded"
            if counters.get("runs_total"):
                counters["runs_total"].labels(subject=req.subject, status=_final_status).inc()
            if histograms.get("run_duration"):
                histograms["run_duration"].labels(status=_final_status).observe(time.time() - t0)
            return RunResponse(
                session_id=session_id,
                permission_allowed=permission_allowed,
                quota_status=quota_status,
                waves_count=0,
                node_count=0,
                failed_node_count=0,
                eval_score=0.0,
                eval_status=_final_status,
                human_review_ticket=None,
                human_review_status="n/a",
                data_model_saved=False,
                governance_results=governance_results,
                duration_ms=(time.time() - t0) * 1000,
            )

        if not permission_allowed:
            _final_status = "permission_denied"
            if counters.get("runs_total"):
                counters["runs_total"].labels(subject=req.subject, status=_final_status).inc()
            if histograms.get("run_duration"):
                histograms["run_duration"].labels(status=_final_status).observe(time.time() - t0)
            return RunResponse(
                session_id=session_id,
                permission_allowed=False,
                quota_status=quota_status,
                waves_count=0,
                node_count=0,
                failed_node_count=0,
                eval_score=0.0,
                eval_status=_final_status,
                human_review_ticket=None,
                human_review_status="n/a",
                data_model_saved=False,
                governance_results=governance_results,
                duration_ms=(time.time() - t0) * 1000,
            )

        # Step 3: Planning.build_graph + execute_plan (LangGraph Wave 并行)
        plan = await self.dynamic.planning.build_graph(req.user_input, req.available_agents)
        exec_result = await self.dynamic.planning.execute_plan(
            plan, {"session_id": session_id}
        )

        # Step 4: Intervention.evaluate (level="all" → L1规则+L2 LLM+L3 人工)
        eval_input: dict[str, Any] = {
            "query": req.user_input,
            "result": str(exec_result.get("execution_trace", {}))[:500],
        }
        eval_result = await self.dynamic.intervention.evaluate(
            eval_input, level=req.eval_level
        )

        # Step 5: DataModel.save — 持久化执行 + 评估摘要
        summary_ns = "hexagon_runs"
        data_model_saved = False
        try:
            await self.stable.data_model.save(
                summary_ns,
                session_id,
                {
                    "session_id": session_id,
                    "user_input": req.user_input[:200],
                    "eval_score": eval_result.get("score", 0.0),
                    "eval_status": eval_result.get("status", "unknown"),
                    "waves_count": exec_result.get("waves_count", 0),
                    "node_count": exec_result.get("execution_trace", {}).get("node_count", 0),
                    "failed_node_count": exec_result.get("execution_trace", {}).get("failed_node_count", 0),
                    "timestamp": time.time(),
                },
            )
            data_model_saved = True
        except Exception:
            data_model_saved = False

        # Step 6: Human Review ticket 状态
        l3_ticket = eval_result.get("l3_ticket_id")
        l3_status = eval_result.get("l3_human_review_status", "n/a")

        trace = exec_result.get("execution_trace", {})

        _final_status = eval_result.get("status", "unknown")
        if counters.get("runs_total"):
            counters["runs_total"].labels(subject=req.subject, status=_final_status).inc()
        if histograms.get("run_duration"):
            histograms["run_duration"].labels(status=_final_status).observe(time.time() - t0)
        if counters.get("quota_tokens_consumed_total"):
            try:
                _tokens = max(1, len(req.user_input) * 2)
                counters["quota_tokens_consumed_total"].labels(subject=req.subject).inc(_tokens)
            except Exception:
                pass

        return RunResponse(
            session_id=session_id,
            permission_allowed=permission_allowed,
            quota_status=quota_status,
            waves_count=exec_result.get("waves_count", 0),
            node_count=trace.get("node_count", 0),
            failed_node_count=trace.get("failed_node_count", 0),
            eval_score=eval_result.get("score", 0.0),
            eval_status=eval_result.get("status", "unknown"),
            human_review_ticket=l3_ticket,
            human_review_status=l3_status,
            data_model_saved=data_model_saved,
            governance_results=governance_results,
            duration_ms=(time.time() - t0) * 1000,
            execution_trace=trace,
        )