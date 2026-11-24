"""Phase 31: 前端 V3 DagCanvas API —— DAG 拓扑 + 实时状态 + Supervisor 时间线 + Plan Diff.

前端 G6/D3 可视化控制台的核心数据端点:
  GET  /v3/dag/canvas/{run_id}          DAG 拓扑 + 节点实时状态
  GET  /v3/supervisor/timeline/{run_id} Supervisor 决策时间线
  GET  /v3/plan/diff/{run_id}           Plan 版本对比 + Patch 可视化
  GET  /v3/wave/gantt/{run_id}          Wave 执行甘特图 + 关键路径
  GET  /v3/reflection/insights/{run_id} CognitiveReflection 洞察列表
"""
from __future__ import annotations

import time as _time
from typing import Any

from fastapi import APIRouter

router = APIRouter(prefix="/v3", tags=["frontend-v3"])


# ── Phase 31: DagCanvas 端点 ──────────────────────────

@router.get("/dag/canvas/{run_id}")
async def get_dag_canvas(run_id: str) -> dict[str, Any]:
    """Phase 31: DagCanvas —— 返回 DAG 拓扑 + 实时节点状态 (G6 驱动).

    数据源: Phase 28 OTel Span data + Phase 27 ReflectionDatabase + event_bus.
    """
    canvas = await _assemble_dag_canvas(run_id)
    if canvas is None:
        return {"run_id": run_id, "nodes": [], "edges": [], "waves": [], "note": "no DAG data for this run yet"}
    return canvas


@router.get("/supervisor/timeline/{run_id}")
async def get_supervisor_timeline(run_id: str) -> dict[str, Any]:
    """Phase 31: SupervisorTimeline —— Supervisor 决策时间线.

    数据: event_bus + Phase 28 Supervisor Span attributes.
    """
    timeline = await _assemble_supervisor_timeline(run_id)
    if timeline is None:
        return {"run_id": run_id, "iterations": [], "note": "no supervisor timeline for this run yet"}
    return timeline


@router.get("/plan/diff/{run_id}")
async def get_plan_diff(run_id: str) -> dict[str, Any]:
    """Phase 31: PlanDiff —— Plan 版本对比 + Patch 可视化.

    数据: Phase 30 DagPlanPatchApplicatorV2 审计日志 + PlanCompiler 产物.
    """
    diff = await _assemble_plan_diff(run_id)
    if diff is None:
        return {"run_id": run_id, "patch_history": [], "total_patches": 0, "note": "no plan diff for this run yet"}
    return diff


@router.get("/wave/gantt/{run_id}")
async def get_wave_gantt(run_id: str) -> dict[str, Any]:
    """Phase 31: WaveGantt —— Wave 执行甘特图 + 关键路径高亮."""
    gantt = await _assemble_wave_gantt(run_id)
    if gantt is None:
        return {"run_id": run_id, "waves": [], "note": "no wave gantt for this run yet"}
    return gantt


@router.get("/reflection/insights/{run_id}")
async def get_reflection_insights(run_id: str) -> dict[str, Any]:
    """Phase 31: ReflectionInsights —— Phase 29 CognitiveReflection 洞察列表.

    数据: Phase 27 ReflectionDatabase (PlanMemoryStore) 持久化的洞察.
    """
    insights = await _assemble_reflection_insights(run_id)
    if insights is None:
        return {"run_id": run_id, "insights": [], "note": "no cognitive reflection data yet (enable_cognitive_reflection=True to enable)"}
    return insights


# ── Helper assemblies (可插拔: 后续接 Phase 27/28/29 数据源) ────────

def _plan_node_diff(initial: Any, final: Any) -> dict[str, int]:
    """计算 initial_plan vs final_plan 节点/边差异统计."""
    if not initial or not final or not isinstance(initial, dict) or not isinstance(final, dict):
        return {"nodes_added": 0, "nodes_removed": 0, "edges_added": 0, "edges_removed": 0}

    init_nodes = {n.get("node_id", n.get("id", "")) for n in initial.get("nodes", []) if isinstance(n, dict)}
    final_nodes = {n.get("node_id", n.get("id", "")) for n in final.get("nodes", []) if isinstance(n, dict)}
    init_edges = {
        (e.get("source", e.get("from", "")), e.get("target", e.get("to", "")))
        for e in initial.get("edges", []) if isinstance(e, dict)
    }
    final_edges = {
        (e.get("source", e.get("from", "")), e.get("target", e.get("to", "")))
        for e in final.get("edges", []) if isinstance(e, dict)
    }
    return {
        "nodes_added": len(final_nodes - init_nodes),
        "nodes_removed": len(init_nodes - final_nodes),
        "edges_added": len(final_edges - init_edges),
        "edges_removed": len(init_edges - final_edges),
    }


async def _assemble_dag_canvas(run_id: str) -> dict[str, Any] | None:
    """组装 DagCanvas 数据 —— Phase 27 ReflectionDatabase 真实数据源, 逐步组装 nodes + edges + waves."""
    try:
        from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase
        db = ReflectionDatabase()

        # Run 级: 取 initial_plan (JSON 反序列化) + final_plan
        run_exp = db._run_experiences.get(run_id)
        initial_plan = None
        final_plan = None
        if run_exp is not None:
            import json as _json
            if run_exp.initial_plan_json:
                try:
                    initial_plan = _json.loads(run_exp.initial_plan_json)
                except Exception:
                    pass
            if run_exp.final_plan_json:
                try:
                    final_plan = _json.loads(run_exp.final_plan_json)
                except Exception:
                    pass

        # Wave 级: 汇总所有 WaveExecutionRecord
        wave_records = []
        if db.wave_store is not None:
            wave_records = await db.wave_store.get_by_run(run_id)

        # 若有真实 WaveExecutionRecord, 组装 node 状态
        nodes_by_id: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        waves: list[dict[str, Any]] = []

        # 从 initial_plan / final_plan 提取静态 DAG 结构
        plan_source = final_plan or initial_plan
        if isinstance(plan_source, dict):
            for n in plan_source.get("nodes", []) or []:
                if isinstance(n, dict):
                    nid = n.get("node_id", "")
                    nodes_by_id[nid] = {
                        "id": nid,
                        "label": n.get("description", n.get("agent_slug", nid))[:60],
                        "agent_slug": n.get("agent_slug", ""),
                        "status": n.get("status", "pending"),
                        "execution_mode": n.get("execution_mode", ""),
                    }
            for n in plan_source.get("nodes", []) or []:
                if isinstance(n, dict):
                    for dep in n.get("depends_on", []) or []:
                        edges.append({"source": dep, "target": n.get("node_id", "")})
            for wi, wave in enumerate(plan_source.get("waves", []) or []):
                waves.append({"wave_index": wi, "node_ids": wave})

        # WaveExecutionRecord 丰富节点运行时状态
        for wr in wave_records:
            node_results = getattr(wr, "node_results", None) or []
            for nr in node_results:
                if not isinstance(nr, dict):
                    continue
                nid = nr.get("node_id", "")
                if nid and nid in nodes_by_id:
                    status = nr.get("status", nodes_by_id[nid]["status"])
                    nodes_by_id[nid]["status"] = status
                    nodes_by_id[nid]["latency_ms"] = nr.get("latency_ms", 0)
                    if nr.get("error"):
                        nodes_by_id[nid]["error"] = nr["error"]

        if nodes_by_id or wave_records:
            return {
                "run_id": run_id,
                "nodes": list(nodes_by_id.values()),
                "edges": edges,
                "waves": waves,
                "critical_path": [],
                "wave_execution_records": [
                    {
                        "wave_index": getattr(wr, "wave_index", 0),
                        "iteration": getattr(wr, "iteration", 0),
                        "completed": getattr(wr, "completed_count", 0),
                        "failed": getattr(wr, "failed_count", 0),
                        "latency_ms": getattr(wr, "latency_ms", 0),
                    }
                    for wr in wave_records
                ],
                "data_source": "phase27_reflection_database",
            }
    except Exception:
        pass

    # Try event_bus for live run
    try:
        from agentportcore.engine.application.deps import event_bus
        if event_bus is not None and hasattr(event_bus, "get_run_events"):
            events = await event_bus.get_run_events(run_id)
            if events:
                return {
                    "run_id": run_id,
                    "nodes": [],
                    "edges": [],
                    "waves": [],
                    "data_source": "event_bus_live",
                    "event_count": len(events),
                }
    except Exception:
        pass

    return None


async def _assemble_supervisor_timeline(run_id: str) -> dict[str, Any] | None:
    """Supervisor 时间线 —— Phase 27 WaveExecutionRecord (PG 优先 > 内存)."""
    try:
        import os, json as _json
        db_url = (
            os.environ.get("AGENTPORTCORE_DATABASE_URL")
            or os.environ.get("DATABASE_URL", "")
            or os.environ.get("AGENTPORTCORE_DB_URL", "")
        ).replace("postgresql+asyncpg://", "postgresql://")
        if db_url:
            from agentportcore.engine.infrastructure.postgres.connection import asyncpg_connect
            conn = await asyncpg_connect(db_url)
            try:
                rows = await conn.fetch(
                    """SELECT wave_index, iteration, node_statuses, avg_latency_ms, success
                       FROM agentportcore.reflection_wave_execution
                       WHERE run_id=$1
                       ORDER BY wave_index, iteration""",
                    run_id,
                )
                if rows:
                    iterations = []
                    for r in rows:
                        node_statuses = _json.loads(r["node_statuses"]) if r["node_statuses"] else {}
                        completed = sum(1 for v in node_statuses.values() if v in ("completed", "success"))
                        failed = sum(1 for v in node_statuses.values() if v in ("failed", "error"))
                        iterations.append({
                            "iteration": r["iteration"],
                            "wave_index": r["wave_index"],
                            "decision": None,
                            "completed": completed,
                            "failed": failed,
                            "latency_ms": r["avg_latency_ms"],
                        })
                    return {
                        "run_id": run_id,
                        "iterations": iterations,
                        "data_source": "phase27_wave_execution_pg",
                    }
            finally:
                await conn.close()
    except Exception:
        pass
    try:
        from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase
        db = ReflectionDatabase()
        waves = await db.get_wave_executions(run_id=run_id)
        if waves:
            return {
                "run_id": run_id,
                "iterations": [
                    {
                        "iteration": w.get("iteration"),
                        "wave_index": w.get("wave_index"),
                        "decision": w.get("supervisor_decision"),
                        "completed": w.get("completed_count"),
                        "failed": w.get("failed_count"),
                        "latency_ms": w.get("latency_ms"),
                    }
                    for w in waves
                ],
                "data_source": "phase27_reflection_database_memory",
            }
    except Exception:
        pass
    return None


async def _assemble_plan_diff(run_id: str) -> dict[str, Any] | None:
    """Plan 版本对比 —— Phase 30 PatchApplicator 审计日志.

    数据源优先级: PostgreSQL 持久化 dag_patch_audit > 进程内内存 audit trail.
    """
    try:
        import os
        db_url = (
            os.environ.get("AGENTPORTCORE_DATABASE_URL")
            or os.environ.get("DATABASE_URL", "")
            or os.environ.get("AGENTPORTCORE_DB_URL", "")
        ).replace("postgresql+asyncpg://", "postgresql://")
        if db_url:
            from agentportcore.engine.infrastructure.postgres.connection import asyncpg_connect
            conn = await asyncpg_connect(db_url)
            try:
                rows = await conn.fetch(
                    """SELECT audit_id, run_id, before_version, after_version, source,
                              success, elapsed_ms, patch_reason, error_msg, timestamp
                       FROM agentportcore.dag_patch_audit
                       WHERE run_id=$1
                       ORDER BY timestamp DESC LIMIT 100""",
                    run_id,
                )
                if rows:
                    patch_history = [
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
                    return {
                        "run_id": run_id,
                        "patch_history": patch_history,
                        "total_patches": len(patch_history),
                        "data_source": "phase30_patch_applicator_pg",
                    }
            finally:
                await conn.close()
    except Exception:
        pass
    try:
        from agentportcore.engine.domain.dynamic.services.patch_applicator import DagPlanPatchApplicatorV2
        applicator = DagPlanPatchApplicatorV2()
        audit_logs = applicator.get_audit_logs(run_id=run_id)
        if audit_logs:
            return {
                "run_id": run_id,
                "patch_history": audit_logs,
                "total_patches": len(audit_logs),
                "data_source": "phase30_patch_applicator_memory",
            }
    except Exception:
        pass
    return None


async def _assemble_wave_gantt(run_id: str) -> dict[str, Any] | None:
    """Wave Gantt —— Phase 27 WaveExecutionRecord (PG 优先 > 内存)."""
    try:
        import os, json as _json
        db_url = (
            os.environ.get("AGENTPORTCORE_DATABASE_URL")
            or os.environ.get("DATABASE_URL", "")
            or os.environ.get("AGENTPORTCORE_DB_URL", "")
        ).replace("postgresql+asyncpg://", "postgresql://")
        if db_url:
            from agentportcore.engine.infrastructure.postgres.connection import asyncpg_connect
            conn = await asyncpg_connect(db_url)
            try:
                rows = await conn.fetch(
                    """SELECT wave_id, run_id, wave_index, iteration, node_statuses,
                              avg_latency_ms, success, started_at, completed_at
                       FROM agentportcore.reflection_wave_execution
                       WHERE run_id=$1
                       ORDER BY wave_index, iteration""",
                    run_id,
                )
                if rows:
                    waves = [
                        {
                            "wave_index": r["wave_index"],
                            "iteration": r["iteration"],
                            "node_statuses": _json.loads(r["node_statuses"]) if r["node_statuses"] else {},
                            "avg_latency_ms": r["avg_latency_ms"],
                            "success": r["success"],
                            "started_at": r["started_at"],
                            "completed_at": r["completed_at"],
                        }
                        for r in rows
                    ]
                    return {
                        "run_id": run_id,
                        "waves": waves,
                        "data_source": "phase27_wave_execution_pg",
                    }
            finally:
                await conn.close()
    except Exception:
        pass
    try:
        from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase
        db = ReflectionDatabase()
        waves = await db.get_wave_executions(run_id=run_id)
        if waves:
            return {
                "run_id": run_id,
                "waves": waves,
                "data_source": "phase27_reflection_database_memory",
            }
    except Exception:
        pass
    return None


async def _assemble_reflection_insights(run_id: str) -> dict[str, Any] | None:
    """Phase 29 洞察 —— Phase 27 PlanMemoryStore (PG 优先 > 内存)."""
    try:
        import os, json as _json
        db_url = (
            os.environ.get("AGENTPORTCORE_DATABASE_URL")
            or os.environ.get("DATABASE_URL", "")
            or os.environ.get("AGENTPORTCORE_DB_URL", "")
        ).replace("postgresql+asyncpg://", "postgresql://")
        if db_url:
            from agentportcore.engine.infrastructure.postgres.connection import asyncpg_connect
            conn = await asyncpg_connect(db_url)
            try:
                row = await conn.fetchrow(
                    """SELECT run_id, success, total_latency_ms, initial_plan_json, final_plan_json,
                              plan_adaptations_json, replan_rounds_json, wave_results_json
                       FROM agentportcore.reflection_run_experience
                       WHERE run_id=$1""",
                    run_id,
                )
                if row:
                    insights = []
                    final_plan = None
                    initial_plan = None
                    if row["final_plan_json"]:
                        final_plan = _json.loads(row["final_plan_json"])
                        insights.append({"type": "final_plan", "content": final_plan})
                    if row["initial_plan_json"]:
                        initial_plan = _json.loads(row["initial_plan_json"])
                        insights.append({"type": "initial_plan", "content": initial_plan})
                    
                    plan_adaptations = _json.loads(row["plan_adaptations_json"]) if row["plan_adaptations_json"] else []
                    replan_rounds = _json.loads(row["replan_rounds_json"]) if row["replan_rounds_json"] else []
                    wave_results = _json.loads(row["wave_results_json"]) if row["wave_results_json"] else []
                    
                    if plan_adaptations:
                        insights.append({"type": "adaptation", "content": plan_adaptations})
                    if replan_rounds:
                        insights.append({"type": "replan_rounds", "content": replan_rounds})
                    if wave_results:
                        insights.append({"type": "wave_results", "content": wave_results})
                    
                    summary = {
                        "total_latency_ms": row["total_latency_ms"],
                        "success": row["success"],
                        "replan_rounds_count": len(replan_rounds),
                        "adaptations_count": len(plan_adaptations) if isinstance(plan_adaptations, list) else 0,
                        "waves_count": len(wave_results) if isinstance(wave_results, list) else 0,
                        "plan_diff": _plan_node_diff(initial_plan, final_plan),
                    }
                    
                    return {
                        "run_id": run_id,
                        "insights": insights,
                        "summary": summary,
                        "plan_patches": [],
                        "success": row["success"],
                        "total_latency_ms": row["total_latency_ms"],
                        "data_source": "phase27_reflection_run_experience_pg",
                    }
            finally:
                await conn.close()
    except Exception:
        pass
    try:
        from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase
        db = ReflectionDatabase()
        plan_mem = await db.get_plan_memory(run_id=run_id)
        if plan_mem and getattr(plan_mem, "insights", None):
            return {
                "run_id": run_id,
                "insights": plan_mem.insights,
                "plan_patches": plan_mem.plan_patches if hasattr(plan_mem, "plan_patches") else [],
                "data_source": "phase27_reflection_database_memory",
            }
    except Exception:
        pass
    return None