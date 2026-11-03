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

    data = metrics.snapshot()
    text = metrics_adapter.render_prometheus(data)
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(content=text, media_type="text/plain; version=0.0.4")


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


if __name__ == "__main__":
    import uvicorn
    from fastapi import FastAPI

    settings = get_settings()
    _app = FastAPI()
    _app.include_router(router)
    uvicorn.run(_app, host=settings.app_host, port=settings.app_port)