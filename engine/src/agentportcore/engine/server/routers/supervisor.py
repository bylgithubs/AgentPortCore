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
