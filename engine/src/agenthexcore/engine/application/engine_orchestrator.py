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
    execution_trace: dict[str, Any] = field(default_factory=dict)


class EngineOrchestrator:
    """三层六边形 Application Facade — 稳定域 + 动态域双核心统一编排。"""

    def __init__(
        self,
        stable: CoreFacade | None = None,
        dynamic: DynamicPortBundle | None = None,
    ) -> None:
        self.stable = stable if stable is not None else get_core_facade()
        self.dynamic = dynamic if dynamic is not None else get_dynamic_bundle()

    async def run(self, req: RunRequest) -> RunResponse:
        t0 = time.time()
        session_id = req.session_id or f"sess_{int(time.time() * 1000)}"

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
            return RunResponse(
                session_id=session_id,
                permission_allowed=permission_allowed,
                quota_status=quota_status,
                waves_count=0,
                node_count=0,
                failed_node_count=0,
                eval_score=0.0,
                eval_status="quota_exceeded",
                human_review_ticket=None,
                human_review_status="n/a",
                data_model_saved=False,
                duration_ms=(time.time() - t0) * 1000,
            )

        if not permission_allowed:
            return RunResponse(
                session_id=session_id,
                permission_allowed=False,
                quota_status=quota_status,
                waves_count=0,
                node_count=0,
                failed_node_count=0,
                eval_score=0.0,
                eval_status="permission_denied",
                human_review_ticket=None,
                human_review_status="n/a",
                data_model_saved=False,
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
            duration_ms=(time.time() - t0) * 1000,
            execution_trace=trace,
        )