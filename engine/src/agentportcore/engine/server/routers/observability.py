from __future__ import annotations

from agentportcore.engine import __version__
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.observability.metrics import metrics
from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(tags=["observability"])


@router.get("/memory/status")
async def memory_status():
    from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

    return JSONResponse(content={"auto_orchestration_enabled": memory_orchestrator.is_enabled})


@router.post("/memory/enable")
async def memory_enable():
    from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

    memory_orchestrator.enable()
    return JSONResponse(content={"enabled": True})


@router.post("/memory/disable")
async def memory_disable():
    from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

    memory_orchestrator.disable()
    return JSONResponse(content={"enabled": False})


# ============================================================
# Phase 2: HITL Approval + OTel + Metrics Prometheus Endpoints
# ============================================================


@router.get("/hitl/approvals")
async def hitl_list_approvals(
    status: str | None = None,
    run_id: str | None = None,
    limit: int = 50,
):
    from agentportcore.engine.application.use_cases.hitl_service import ApprovalStatus, hitl_service

    s = ApprovalStatus(status) if status else None
    reqs = hitl_service.list_requests(status=s, run_id=run_id, limit=limit)
    return JSONResponse(
        content={
            "count": len(reqs),
            "requests": [
                {
                    "request_id": r.request_id,
                    "run_id": r.run_id,
                    "step_id": r.step_id,
                    "tool_name": r.tool_name,
                    "risk_level": r.risk_level,
                    "status": r.status.value,
                    "reason": r.reason,
                    "created_at": r.created_at,
                    "timeout_at": r.timeout_at,
                }
                for r in reqs
            ],
        }
    )


@router.post("/hitl/approvals/{request_id}/approve")
async def hitl_approve(request_id: str, body: dict | None = None):
    from agentportcore.engine.application.use_cases.hitl_service import hitl_service

    comment = (body or {}).get("comment") if body else None
    approver = (body or {}).get("approver_uid", "admin") if body else "admin"
    req = hitl_service.approve(request_id, approver_uid=approver, comment=comment)
    return JSONResponse(content={"status": req.status.value, "request_id": req.request_id})


@router.post("/hitl/approvals/{request_id}/reject")
async def hitl_reject(request_id: str, body: dict | None = None):
    from agentportcore.engine.application.use_cases.hitl_service import hitl_service

    comment = (body or {}).get("comment", "Rejected") if body else "Rejected"
    approver = (body or {}).get("approver_uid", "admin") if body else "admin"
    req = hitl_service.reject(request_id, approver_uid=approver, comment=comment)
    return JSONResponse(content={"status": req.status.value, "request_id": req.request_id})


@router.get("/hitl/snapshot")
async def hitl_snapshot():
    from agentportcore.engine.application.use_cases.hitl_service import hitl_service

    return JSONResponse(content=hitl_service.snapshot())


@router.get("/otel/step-spans")
async def otel_step_span_snapshot():
    from agentportcore.engine.infrastructure.observability.step_span_bridge import step_span_bridge

    return JSONResponse(content=step_span_bridge.snapshot())


@router.get("/otel/traces/{trace_id}")
async def otel_get_trace(trace_id: str):
    from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

    spans = tracer.get_trace_spans(trace_id)
    return JSONResponse(content={"trace_id": trace_id, "span_count": len(spans), "spans": spans})


@router.get("/metrics")
async def metrics_json():

    data = metrics.snapshot()
    return JSONResponse(content=data)


@router.get("/metrics/prometheus")
async def metrics_prometheus():
    from agentportcore.engine.infrastructure.observability.metrics_prometheus import metrics_adapter
    from agentportcore.engine.infrastructure.observability.slo_tracker import get_slo_tracker

    data = metrics.snapshot()
    text = metrics_adapter.render_prometheus(data)
    try:
        slo_tracker = get_slo_tracker()
        slo_text = slo_tracker.prometheus_snapshot()
        text = text + slo_text
    except Exception:
        pass
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(content=text, media_type="text/plain; version=0.0.4")


@router.get("/slo")
async def slo_status(evaluate: bool = False):
    from agentportcore.engine.infrastructure.observability.slo_tracker import get_slo_tracker

    tracker = get_slo_tracker()
    if evaluate:
        tracker.check_and_alert()
    results = tracker.evaluate_all()
    consecutive = tracker.get_consecutive_breaches()
    compliant_count = sum(1 for r in results.values() if r.get("compliant"))
    total = len(results)
    return JSONResponse(
        content={
            "summary": {
                "total_slos": total,
                "compliant": compliant_count,
                "breached": total - compliant_count,
                "compliance_rate": round(compliant_count / total, 4) if total else 0,
            },
            "slos": results,
            "consecutive_breaches": consecutive,
        }
    )


@router.get("/slo/breaches")
async def slo_breaches(limit: int = 50):
    from agentportcore.engine.infrastructure.observability.slo_tracker import get_slo_tracker

    tracker = get_slo_tracker()
    breaches = tracker.get_breach_history(limit=limit)
    return JSONResponse(content={"count": len(breaches), "breaches": breaches})


@router.post("/slo/evaluate")
async def slo_evaluate():
    from agentportcore.engine.infrastructure.observability.slo_tracker import get_slo_tracker

    tracker = get_slo_tracker()
    breaches = tracker.check_and_alert()
    return JSONResponse(
        content={
            "breach_count": len(breaches),
            "breaches": breaches,
            "consecutive_breaches": tracker.get_consecutive_breaches(),
        }
    )


@router.get("/system")
async def system_status():
    from agentportcore.engine.application.use_cases.hitl_service import hitl_service
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.infrastructure.observability.otel_tracer import tracer
    from agentportcore.engine.infrastructure.observability.step_span_bridge import step_span_bridge

    s = get_settings()
    return JSONResponse(
        content={
            "version": f"v{__version__}",
            "settings": {
                "governance_enabled": s.governance_enabled,
                "hitl_enabled": s.hitl_enabled,
                "otel_exporter": s.otel_exporter,
                "metrics_enabled": s.metrics_enabled,
                "step_trace_enabled": s.step_trace_enabled,
                "otel_step_span_export": s.otel_step_span_export,
                "memory_auto_orchestration": s.memory_auto_orchestration,
                "webhook_enabled": s.webhook_enabled,
                "sandbox_mode": s.sandbox_mode,
            },
            "hitl": hitl_service.snapshot(),
            "step_span_bridge": step_span_bridge.snapshot(),
            "tracer_mode": tracer.get_mode(),
            "metrics_system": metrics.system_stats(),
        }
    )


# ============================================================
# Phase 3: Three-Layer Eval + Blackboard + Checkpoint + A2A Trace
# ============================================================


@router.get("/blackboard/{run_id}")
async def blackboard_get(run_id: str, key: str | None = None):
    from agentportcore.engine.domain.dynamic import execution_blackboard

    if key:
        return JSONResponse(
            content={
                "run_id": run_id,
                "key": key,
                "value": execution_blackboard.read(run_id=run_id, key=key),
            }
        )
    return JSONResponse(
        content={
            "run_id": run_id,
            "entries": execution_blackboard.snapshot(run_id=run_id),
            "keys": execution_blackboard.keys(run_id=run_id),
        }
    )


@router.post("/blackboard/{run_id}/merge-memory")
async def blackboard_merge_memory(run_id: str, body: dict | None = None):
    from agentportcore.engine.infrastructure.postgres.blackboard_persistence import blackboard_persistence

    agent_id = (body or {}).get("agent_id") if body else None
    merged = await blackboard_persistence.merge_to_memory(run_id, agent_id)
    return JSONResponse(content={"run_id": run_id, "merged_entries": merged})


@router.post("/system/version-upgrade")
async def version_upgrade_notice():
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    return JSONResponse(
        content={
            "current_version": f"v{__version__}",
            "phase3_features": {
                "evaluation_framework": {
                    "l1_rule_based": s.eval_l1_enabled,
                    "l2_llm_judge": s.eval_l2_enabled,
                    "l3_hitl_review": s.eval_l3_enabled,
                },
                "blackboard_persistence": s.blackboard_persistence_enabled,
                "blackboard_memory_merge": s.blackboard_memory_merge_enabled,
                "checkpoint_postgres": s.checkpoint_store,
                "a2a_trace_context": s.a2a_trace_context_enabled,
            },
        }
    )


# ============================================================
# Config Canary Management (灰度配置管理)
# ============================================================


@router.get("/config/canary/{config_group}")
async def canary_status(config_group: str):
    from agentportcore.engine.config_loader.config_canary import get_config_canary

    canary = get_config_canary(config_group)
    return JSONResponse(
        content={
            "config_group": config_group,
            "stats": canary.get_stats(),
        }
    )


@router.post("/config/canary/{config_group}/mode")
async def canary_set_mode(config_group: str, body: dict):
    """设置灰度模式: off / shadow / canary / on.

    body: {"mode": "canary", "canary_percent": 10}
    """
    from agentportcore.engine.config_loader.config_canary import (
        ConfigCanaryManager,
        get_config_canary,
    )

    mode = body.get("mode")
    if mode not in ("off", "shadow", "canary", "on"):
        return JSONResponse(
            status_code=400,
            content={"error": f"invalid mode: {mode}, must be one of off/shadow/canary/on"},
        )

    canary = get_config_canary(config_group)
    canary._config["mode"] = mode
    if mode == "canary":
        canary._config["canary_percent"] = int(body.get("canary_percent", canary._config.get("canary_percent", 0)))

    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO agentportcore.unified_runtime_config (config_group, config_value, version) "
                    "VALUES (%s, jsonb_build_object('mode', %s::text), 1) "
                    "ON CONFLICT (config_group) DO UPDATE SET "
                    "config_value = jsonb_set(unified_runtime_config.config_value, '{mode}', to_jsonb(%s::text)), "
                    "version = unified_runtime_config.version + 1",
                    (config_group, mode, mode),
                )
                if mode == "canary":
                    cur.execute(
                        "UPDATE agentportcore.unified_runtime_config SET "
                        "config_value = jsonb_set(config_value, '{canary_percent}', to_jsonb(%s::text)), "
                        "version = version + 1 WHERE config_group = %s",
                        (str(canary._config["canary_percent"]), config_group),
                    )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": f"failed to persist: {exc}"})

    return JSONResponse(
        content={
            "config_group": config_group,
            "mode": mode,
            "canary_percent": canary._config.get("canary_percent", 0),
            "stats": canary.get_stats(),
        }
    )


@router.post("/config/canary/{config_group}/rollback")
async def canary_rollback(config_group: str):
    """手动触发回滚到稳定配置."""
    from agentportcore.engine.config_loader.config_canary import get_config_canary

    canary = get_config_canary(config_group)
    cooldown = float(canary._config.get("rollback_cooldown_seconds", 60))
    import time

    canary._rolled_back_until = time.monotonic() + cooldown
    return JSONResponse(
        content={
            "config_group": config_group,
            "rollback_active": True,
            "rollback_remaining": cooldown,
        }
    )


@router.post("/config/canary/{config_group}/reset")
async def canary_reset(config_group: str):
    """重置回滚状态和错误窗口."""
    from agentportcore.engine.config_loader.config_canary import get_config_canary

    canary = get_config_canary(config_group)
    canary._rolled_back_until = 0.0
    canary._error_window.clear()
    return JSONResponse(
        content={
            "config_group": config_group,
            "rollback_active": False,
            "stats": canary.get_stats(),
        }
    )


@router.get("/tool-health")
async def tool_health_status():
    from agentportcore.engine.planning.tool_health import get_tool_health_checker

    checker = get_tool_health_checker()
    return JSONResponse(content=checker.get_stats())


if __name__ == "__main__":
    import uvicorn
    from fastapi import FastAPI

    settings = get_settings()
    _app = FastAPI()
    _app.include_router(router)
    uvicorn.run(_app, host=settings.app_host, port=settings.app_port)