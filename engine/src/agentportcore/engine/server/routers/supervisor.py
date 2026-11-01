"""Phase 11-17 API Router — Supervisor Loop, BatchReplanner, CausalGraph, DeltaCheckpoint endpoints.

所有端点默认关闭 (settings 开关控制).
- Supervisor Loop: POST /supervisor-loop — 启动 LangGraph While-Loop 执行
- BatchReplan: POST /batch-replan — 批量并行重规划
- Checkpoint Delta: GET/POST /checkpoints/{run_id} — 增量 Checkpoint 读写
- CausalGraph: GET /causal-graph/{plan_id} — CausalGraph 可视化数据
- FederationCircuit: GET /federation-circuits — Agent 粒度熔断状态
- DynamicMode: POST /dynamic-mode/classify — 运行时 ExecutionMode 分类
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from loguru import logger

router = APIRouter(prefix="/supervisor", tags=["supervisor-loop-v2"])


def _settings() -> Any:
    from agentportcore.engine.config.settings import get_settings
    return get_settings()


# ── Request Models ──────────────────────────────────────────
class SupervisorLoopRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=8000)
    complexity_level: str = Field(default="L2")
    conversation_history: list[dict[str, str]] = Field(default_factory=list)
    available_agents: list[str] = Field(default_factory=list)
    baseline_plan_id: str | None = None
    max_iterations: int | None = None
    max_replans_per_run: int | None = None


class BatchReplanRequest(BaseModel):
    run_id: str
    failed_nodes: list[dict[str, Any]] = Field(default_factory=list)
    dag_plan_id: str | None = None
    supervisor_hint: str = ""


class DynamicModeClassifyRequest(BaseModel):
    node_id: str
    agent_slug: str | None = None
    current_mode: str = "COLLABORATIVE"
    node_latency_ms: float = 0.0
    node_error_count: int = 0
    dep_count: int = 0
    has_critical_input: bool = False


# ── Response Models ──────────────────────────────────────────
class SupervisorLoopResponse(BaseModel):
    run_id: str
    iteration: int
    supervisor_decision: str | None
    supervisor_rationale: str = ""
    replan_count: int
    elapsed_ms: float
    final_plan_nodes: int = 0


class BatchReplanResponse(BaseModel):
    run_id: str
    total_nodes_processed: int = 0
    conflicts: list[str] = Field(default_factory=list)
    failed_groups: list[str] = Field(default_factory=list)
    elapsed_ms: float = 0.0


class DynamicModeDecisionResponse(BaseModel):
    node_id: str
    mode: str
    reason: str
    confidence: float
    is_change: bool


class CausalGraphResponse(BaseModel):
    plan_id: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CheckpointDeltaResponse(BaseModel):
    run_id: str
    iteration: int
    node_status_changes: dict[str, Any] = Field(default_factory=dict)
    supervisor_decision: str | None = None
    elapsed_ms_at_snapshot: float = 0.0
    created_at: float = 0.0


class FederationCircuitStateResponse(BaseModel):
    engine_id: str
    agent_slug: str
    circuit_state: str
    failure_count: int = 0
    success_count: int = 0
    opened_at: float | None = None
    half_open_probe_count: int = 0


# ── Endpoints ────────────────────────────────────────────────
@router.post("/loop", response_model=SupervisorLoopResponse)
async def run_supervisor_loop(req: SupervisorLoopRequest) -> SupervisorLoopResponse:
    s = _settings()
    if not getattr(s, "enable_supervisor_loop", False):
        raise HTTPException(status_code=404, detail="SupervisorLoop disabled via settings (enable_supervisor_loop=false)")

    from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent

    agent = PlannerAgent()
    run_id = str(uuid.uuid4())
    start = time.time()

    _delta_enabled = bool(getattr(s, "enable_delta_checkpoint", False))
    if _delta_enabled:
        try:
            from agentportcore.engine.infrastructure.checkpoint.delta_store import PostgresDeltaCheckpointStore
            PostgresDeltaCheckpointStore.instance().save_baseline(run_id, dag_plan=None)
        except Exception:
            pass

    result = await agent.run_supervisor_loop(
        query=req.query,
        complexity_level=req.complexity_level,
        conversation_history=req.conversation_history,
        available_agents=req.available_agents,
        ctx={"run_id": run_id},
    )

    def _get(obj: Any, key: str, default: Any = None) -> Any:
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    final_plan = _get(result, "final_plan")
    final_nodes = len(getattr(final_plan, "nodes", []) or []) if final_plan else 0

    return SupervisorLoopResponse(
        run_id=run_id,
        iteration=_get(result, "iteration", 0),
        supervisor_decision=_get(result, "supervisor_decision", "CONTINUE"),
        supervisor_rationale=_get(result, "supervisor_rationale", ""),
        replan_count=_get(result, "replan_count", 0),
        elapsed_ms=(time.time() - start) * 1000,
        final_plan_nodes=final_nodes,
    )


@router.post("/batch-replan", response_model=BatchReplanResponse)
async def run_batch_replan(req: BatchReplanRequest) -> BatchReplanResponse:
    s = _settings()
    if not getattr(s, "enable_batch_replanner", False):
        raise HTTPException(status_code=404, detail="BatchReplanner disabled via settings (enable_batch_replanner=false)")

    from agentportcore.engine.domain.dynamic.services.batch_replanner import BatchReplanner
    from agentportcore.engine.domain.entities.supervisor import BatchReplanRequest as _InternalReq, NodeFailure

    replanner = BatchReplanner()
    internal = _InternalReq(
        dag_plan=None,
        node_failures=[
            NodeFailure(
                node_id=fn.get("node_id", ""),
                reason=fn.get("reason", ""),
                error_message=fn.get("error_message", ""),
            )
            for fn in req.failed_nodes
        ],
        supervisor_hint=req.supervisor_hint,
    )
    result = await replanner.replan_batch(request=internal)

    return BatchReplanResponse(
        run_id=req.run_id,
        total_nodes_processed=result.total_nodes_processed,
        conflicts=result.conflicts,
        failed_groups=result.failed_groups,
        elapsed_ms=result.elapsed_ms,
    )


@router.post("/dag-plan/{plan_id}/patch")
async def apply_dag_plan_patch(plan_id: str, body: dict) -> dict:
    """Phase 30: 独立 DagPlanPatch 应用端点 —— 通过 DagPlanPatchApplicatorV2 触发完整审计日志."""
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.domain.entities.dag import DagPlanPatch
    from agentportcore.engine.domain.dynamic.services.patch_applicator import DagPlanPatchApplicatorV2
    import time

    run_id = body.get("run_id", f"api-{int(time.time() * 1000):x}")
    patch = DagPlanPatch(
        added_nodes=body.get("added_nodes", []),
        removed_node_ids=body.get("removed_node_ids", []),
        modified_nodes=body.get("modified_nodes", {}),
        added_edges=body.get("added_edges", []),
        removed_edges=body.get("removed_edges", []),
        patch_reason=body.get("patch_reason", "api_patch"),
        replan_strategy=body.get("replan_strategy"),
        applied=True,
        patch_applied_at=time.time(),
    )

    s = get_settings()
    applicator = DagPlanPatchApplicatorV2(audit_log=getattr(s, "enable_patch_applicator_v2", True))
    result = await applicator.apply(
        dag_plan=None,
        patch=patch,
        source="api",
        run_id=run_id,
    )
    audit = getattr(result, "audit_log", None)
    return {
        "plan_id": plan_id,
        "run_id": run_id,
        "patch_applied": getattr(result, "success", False),
        "patch_reason": body.get("patch_reason", "api_patch"),
        "added_nodes": len(patch.added_nodes),
        "removed_nodes": len(patch.removed_node_ids),
        "modified_nodes": len(patch.modified_nodes),
        "patch_applied_at": patch.patch_applied_at,
        "elapsed_ms": getattr(result, "elapsed_ms", 0.0),
        "audit_id": getattr(audit, "audit_id", None) if audit else None,
        "after_version": getattr(result, "after_version", 0),
        "error": getattr(result, "error", "") or "",
    }


@router.get("/dag-plan/{plan_id}/audit", response_model=list[dict])
async def get_dag_plan_audit_log(
    plan_id: str,
    run_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """Phase 31: 前端 DagPlanAuditLogPanel 查询审计日志 (支持 run_id 过滤)."""
    import os
    db_url = (
        os.environ.get("AGENTPORTCORE_DATABASE_URL")
        or os.environ.get("DATABASE_URL", "")
        or os.environ.get("AGENTPORTCORE_DB_URL", "")
    ).replace("postgresql+asyncpg://", "postgresql://")
    if not db_url:
        return []
    try:
        import asyncpg
        conn = await asyncpg.connect(db_url)
        try:
            if run_id:
                rows = await conn.fetch(
                    """SELECT audit_id, run_id, before_version, after_version, source,
                              success, elapsed_ms, patch_reason, error_msg, timestamp
                       FROM agentportcore.dag_patch_audit
                       WHERE run_id=$1
                       ORDER BY timestamp DESC LIMIT $2""",
                    run_id, min(limit, 500),
                )
            else:
                rows = await conn.fetch(
                    """SELECT audit_id, run_id, before_version, after_version, source,
                              success, elapsed_ms, patch_reason, error_msg, timestamp
                       FROM agentportcore.dag_patch_audit
                       ORDER BY timestamp DESC LIMIT $1""",
                    min(limit, 500),
                )
            return [
                {
                    "audit_id": r["audit_id"],
                    "run_id": r["run_id"],
                    "before_version": r["before_version"],
                    "after_version": r["after_version"],
                    "source": r["source"],
                    "success": r["success"],
                    "elapsed_ms": r["elapsed_ms"],
                    "patch_reason": r["patch_reason"],
                    "error_msg": r["error_msg"],
                    "timestamp": str(r["timestamp"]) if r["timestamp"] else None,
                }
                for r in rows
            ]
        finally:
            await conn.close()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"audit query failed: {exc}")


@router.get("/reflection/runs", response_model=list[dict])
async def list_reflection_runs(
    limit: int = 30,
) -> list[dict]:
    """Phase 31: 前端 ReflectionInsightsPanel 查询 reflection_run_experience."""
    import os, json
    db_url = (
        os.environ.get("AGENTPORTCORE_DATABASE_URL")
        or os.environ.get("DATABASE_URL", "")
        or os.environ.get("AGENTPORTCORE_DB_URL", "")
    ).replace("postgresql+asyncpg://", "postgresql://")
    if not db_url:
        return []
    try:
        import asyncpg
        conn = await asyncpg.connect(db_url)
        try:
            rows = await conn.fetch(
                """SELECT run_id, user_query, complexity_level, success,
                          total_latency_ms, created_at, updated_at
                   FROM agentportcore.reflection_run_experience
                   ORDER BY created_at DESC LIMIT $1""",
                min(limit, 200),
            )
            return [
                {
                    "run_id": r["run_id"],
                    "user_query": r["user_query"][:200] if r["user_query"] else "",
                    "complexity_level": r["complexity_level"],
                    "success": r["success"],
                    "total_latency_ms": r["total_latency_ms"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]
        finally:
            await conn.close()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"reflection runs query failed: {exc}")


@router.get("/reflection/runs/{run_id}/waves", response_model=list[dict])
async def get_reflection_waves(run_id: str) -> list[dict]:
    """Phase 31: 前端 WaveGanttPanel 查询 wave execution 详情."""
    import os
    db_url = (
        os.environ.get("AGENTPORTCORE_DATABASE_URL")
        or os.environ.get("DATABASE_URL", "")
        or os.environ.get("AGENTPORTCORE_DB_URL", "")
    ).replace("postgresql+asyncpg://", "postgresql://")
    if not db_url:
        return []
    try:
        import asyncpg
        conn = await asyncpg.connect(db_url)
        try:
            rows = await conn.fetch(
                """SELECT wave_id, wave_index, iteration, success,
                          avg_latency_ms, started_at, completed_at
                   FROM agentportcore.reflection_wave_execution
                   WHERE run_id=$1
                   ORDER BY iteration, wave_index""",
                run_id,
            )
            return [
                {
                    "wave_id": r["wave_id"],
                    "wave_index": r["wave_index"],
                    "iteration": r["iteration"],
                    "success": r["success"],
                    "avg_latency_ms": r["avg_latency_ms"],
                    "started_at": r["started_at"],
                    "completed_at": r["completed_at"],
                }
                for r in rows
            ]
        finally:
            await conn.close()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"wave query failed: {exc}")


@router.post("/dynamic-mode/classify", response_model=DynamicModeDecisionResponse)
async def classify_dynamic_mode(req: DynamicModeClassifyRequest) -> DynamicModeDecisionResponse:
    s = _settings()
    if not getattr(s, "enable_dynamic_execution_mode", False):
        raise HTTPException(status_code=404, detail="DynamicExecutionMode disabled via settings")

    from agentportcore.engine.domain.dynamic.services.dynamic_execution_mode import DynamicExecutionModeClassifier
    classifier = DynamicExecutionModeClassifier.instance()

    mock_node = type("_Node", (), {
        "node_id": req.node_id,
        "agent_slug": req.agent_slug,
        "execution_mode": req.current_mode,
        "depends_on": list(range(req.dep_count)),
        "priority": 50,
    })()
    decision = await classifier.classify(mock_node)

    return DynamicModeDecisionResponse(
        node_id=req.node_id,
        mode=decision.mode,
        reason=decision.reason,
        confidence=decision.confidence,
        is_change=decision.is_change,
    )


@router.get("/causal-graph/{plan_id}", response_model=CausalGraphResponse)
async def get_causal_graph(plan_id: str) -> CausalGraphResponse:
    s = _settings()
    if not getattr(s, "enable_causal_graph", False):
        raise HTTPException(status_code=404, detail="CausalGraph disabled via settings")

    warnings: list[str] = []
    from agentportcore.engine.domain.entities.causal import CausalGraph
    cg = CausalGraph()

    errors = cg.validate()
    if errors:
        warnings.extend(errors)

    return CausalGraphResponse(
        plan_id=plan_id,
        nodes=[{"node_id": nid} for nid in cg.node_ids],
        edges=[{
            "from": e.from_node,
            "to": e.to_node,
            "type": e.edge_type,
            "condition_expr": e.condition_expr,
            "max_loops": e.max_loops,
        } for e in cg.causal_edges],
        warnings=warnings,
    )


@router.get("/federation-circuits", response_model=list[FederationCircuitStateResponse])
async def list_federation_circuits() -> list[FederationCircuitStateResponse]:
    s = _settings()
    if not getattr(s, "federation_circuit_v2_enabled", False):
        raise HTTPException(status_code=404, detail="FederationCircuit v2 disabled via settings")

    from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import FederationCircuitBreakerV2
    cb = FederationCircuitBreakerV2.instance()
    states = cb.all_states()

    return [
        FederationCircuitStateResponse(
            engine_id=k.split(":")[0],
            agent_slug=k.split(":")[1] if ":" in k else "*",
            circuit_state=v["state"],
            failure_count=v["failure_count"],
            success_count=v["success_count"],
            opened_at=v.get("opened_at"),
            half_open_probe_count=v.get("half_open_probe_count", 0),
        )
        for k, v in states.items()
    ]


@router.get("/checkpoints/{run_id}", response_model=CheckpointDeltaResponse)
async def get_latest_checkpoint(run_id: str) -> CheckpointDeltaResponse:
    s = _settings()
    if not getattr(s, "enable_delta_checkpoint", False):
        raise HTTPException(status_code=404, detail="DeltaCheckpoint disabled via settings")

    from agentportcore.engine.infrastructure.checkpoint.delta_store import PostgresDeltaCheckpointStore
    store = PostgresDeltaCheckpointStore.instance()
    latest_iter = store.latest_checkpoint_iteration(run_id)

    if latest_iter < 0:
        raise HTTPException(status_code=404, detail=f"No checkpoint for run {run_id}")

    snapshot = await store.replay_to(run_id, latest_iter)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"Checkpoint replay failed for run {run_id}")

    return CheckpointDeltaResponse(
        run_id=run_id,
        iteration=snapshot.iteration,
        supervisor_decision=snapshot.supervisor_decision,
        elapsed_ms_at_snapshot=0.0,
        created_at=snapshot.restored_at,
    )

# ── Phase 11: SSE Streaming Endpoints (event_bus 真实订阅) ────────────────
@router.get("/loop/stream")
async def stream_supervisor_loop_events(
    query: str | None = None,
    run_id: str | None = None,
) -> Any:
    """Phase 11: SSE 事件流 —— Supervisor Loop 迭代进度实时推送.

    两种模式:
      1. run_id 存在 → 订阅 event_bus 真实事件 (supervisor_loop_complete, batch_replan_complete)
      2. run_id 不存在 → 快速 mock 流 (前端开发用)

    事件类型:
      - supervisor.start              (初始 Plan)
      - supervisor.iteration          (每次循环开始)
      - supervisor.wave.complete      (Wave 执行完成)
      - supervisor.decision           (Supervisor 决策)
      - supervisor.replan.applied     (重规划已应用)
      - supervisor_loop_complete      (Supervisor 循环结束, Phase 11 真实事件)
      - batch_replan_complete         (BatchReplanner 完成, Phase 12 真实事件)
      - supervisor.done               (循环结束)
    """
    from fastapi.responses import StreamingResponse
    import time as _time

    async def _gen_real():
        yield _sse_event("supervisor.start", {"query_preview": (query or "")[:100], "ts": _time.time()})
        try:
            from agentportcore.engine.application.deps import event_bus as _eb
            if _eb is not None and run_id:
                async for evt in _eb.subscribe(run_id):
                    etype = evt.get("event_type", "")
                    payload = evt.get("payload", {})
                    if etype in ("supervisor_loop_complete", "batch_replan_complete"):
                        yield _sse_event(etype, payload)
                    if etype in ("run_completed", "run_failed"):
                        yield _sse_event("supervisor.done", payload)
                        break
            else:
                for i in range(8):
                    yield _sse_event("supervisor.iteration", {"iteration": i + 1, "ts": _time.time()})
                    await _async_sleep(0.02)
                    yield _sse_event("supervisor.wave.complete", {"wave_index": i, "completed_count": 3, "ts": _time.time()})
                    await _async_sleep(0.02)
                yield _sse_event("supervisor.done", {"final_nodes": 8, "ts": _time.time()})
        except asyncio.CancelledError:
            yield _sse_event("supervisor.abort", {"reason": "cancelled", "ts": _time.time()})
        except Exception as exc:
            yield _sse_event("supervisor.error", {"error": str(exc), "ts": _time.time()})
        finally:
            yield _sse_event("supervisor.stream_end", {"ts": _time.time()})

    return StreamingResponse(_gen_real(), media_type="text/event-stream")


def _sse_event(event: str, data: dict[str, Any]) -> str:
    import json
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


async def _async_sleep(seconds: float) -> None:
    import asyncio
    await asyncio.sleep(seconds)