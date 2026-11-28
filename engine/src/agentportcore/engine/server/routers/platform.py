from __future__ import annotations

import json
from time import time

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler
from agentportcore.engine.infrastructure.audit import audit_logger
from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.lease_manager import reconcile_expired_run_leases
from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository
from agentportcore.engine.server.constants import SERVER_START_TIME as START_TIME
from agentportcore.engine.server.deps.auth import get_current_user, require_min_role, require_system_action
from agentportcore.engine.server.schemas import AdminStatsResponse, GraphStatsResponse, SecurityHealthResponse
from agentportcore.engine.server.schemas.auth_schemas import UserResponse
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from loguru import logger
from sqlalchemy import func, select, text

_token_budget_mgr = None


def _get_token_budget_mgr():
    global _token_budget_mgr
    if _token_budget_mgr is None:
        from agentportcore.engine.infrastructure.audit.token_budget import TokenBudgetManager

        _token_budget_mgr = TokenBudgetManager()
    return _token_budget_mgr


router = APIRouter(tags=["platform"])


@router.get("/security/health", response_model=SecurityHealthResponse)
async def security_health_check() -> SecurityHealthResponse:
    from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import ensure_rls_policies

    try:
        await ensure_rls_policies()
        return SecurityHealthResponse(rls="ok", status="healthy")
    except Exception as exc:
        return SecurityHealthResponse(rls="unavailable", error=str(exc))


@router.get("/admin/stats", response_model=AdminStatsResponse)
async def admin_stats(_=Depends(require_min_role("ops"))) -> AdminStatsResponse:

    from agentportcore.engine.agents.base import graph_registry
    from agentportcore.engine.infrastructure.postgres.models import (
        AgentConfigInstance,
        AgentRun,
        KnowledgeBase,
    )

    sched_stats = scheduler.stats()
    graph_reg_stats = graph_registry.stats

    total_runs = 0
    active_runs = sched_stats["active_tasks"]
    total_users = 0
    total_projects = 0
    total_kbs = 0
    total_threads = 0
    plans_created = 0
    total_instances = 0

    try:
        async with db_manager.session() as db:
            r1 = await db.execute(select(func.count()).select_from(AgentRun))
            total_runs = r1.scalar() or 0
            r2 = await db.execute(select(func.count(func.distinct(AgentRun.uid))).select_from(AgentRun))
            total_users = r2.scalar() or 0
            r3 = await db.execute(
                select(func.count(func.distinct(AgentRun.project_id)))
                .select_from(AgentRun)
                .where(AgentRun.project_id.isnot(None))
            )
            total_projects = r3.scalar() or 0
            r_threads = await db.execute(
                select(func.count(func.distinct(AgentRun.conversation_thread_id))).select_from(AgentRun)
            )
            total_threads = r_threads.scalar() or 0
            r_kbs = await db.execute(
                select(func.count()).select_from(KnowledgeBase).where(KnowledgeBase.is_deleted.is_(False))
            )
            total_kbs = r_kbs.scalar() or 0
            r_instances = await db.execute(select(func.count()).select_from(AgentConfigInstance))
            total_instances = r_instances.scalar() or 0
            r_reg = await db.execute(text("SELECT to_regclass('plans')"))
            if r_reg.scalar() is not None:
                r_plans = await db.execute(text("SELECT COUNT(*) FROM plans"))
                plans_created = r_plans.scalar() or 0
    except Exception as exc:
        logger.warning(f"admin stats db query failed: {exc}")

    return AdminStatsResponse(
        total_runs=total_runs,
        active_runs=active_runs,
        total_users=total_users,
        total_projects=total_projects,
        total_kbs=total_kbs,
        total_threads=total_threads,
        plans_created=plans_created,
        total_instances=total_instances,
        graph_stats=GraphStatsResponse(
            total_cached=graph_reg_stats.get("total", 0),
            hits=graph_reg_stats.get("hits", 0),
            misses=graph_reg_stats.get("misses", 0),
            hit_rate=graph_reg_stats.get("hit_rate", 0.0),
        ),
        uptime_seconds=time() - START_TIME,
    )


@router.get("/admin/metrics/snapshot")
async def metrics_snapshot(_=Depends(require_min_role("ops"))):
    return metrics.snapshot()


@router.get("/config")
async def get_config(_=Depends(require_min_role("ops"))):
    settings = get_settings()
    return {
        "tenant_mode": settings.tenant_mode,
        "scheduler_mode": settings.scheduler_mode,
        "distributed_backend": settings.distributed_backend,
        "router_strategy": settings.router_strategy,
        "router_embedding_weight": settings.router_embedding_weight,
        "router_keyword_weight": settings.router_keyword_weight,
        "swarm_v20_mode": settings.swarm_v20_mode,
        "hybrid_search_enabled": True,
        "checkpoint_enabled": settings.checkpoint_enabled,
        "checkpoint_store": settings.checkpoint_store,
        "mcp_enabled": settings.mcp_enabled,
        "a2a_enabled": settings.a2a_enabled,
        "agui_enabled": settings.agui_enabled,
        "llm_replan_enabled": settings.enable_llm_replan,
        "dag_persistence_enabled": settings.dag_persistence_enabled,
        "agent_market_enabled": settings.agent_market_enabled,
        "max_parallel_runs": settings.max_parallel_runs,
        "max_concurrent_runs_per_user": settings.max_concurrent_runs_per_user,
        "otel_exporter": settings.otel_exporter,
        "dynamic_agent_registration": settings.dynamic_agent_registration,
    }


# ═══════════════════════════════════════════════════════════
# Swarm V20 动态路由配置管理接口
# ═══════════════════════════════════════════════════════════


@router.get("/parallel-groups")
async def list_parallel_groups(_=Depends(require_min_role("ops"))):
    async with db_manager.session() as db:
        rows = (await db.execute(text(
            "SELECT id, name, description, strategy, agent_slugs, tool_acl, enabled, priority, created_at, updated_at "
            "FROM agentportcore.parallel_groups_v20 ORDER BY priority DESC, name ASC"
        ))).mappings().all()
        return [dict(r) for r in rows]


@router.put("/parallel-groups/{group_id}")
async def update_parallel_group(group_id: str, payload: dict, _=Depends(require_system_action("config:manage"))):
    agent_slugs = payload.get("agent_slugs")
    tool_acl = payload.get("tool_acl")
    enabled = payload.get("enabled")
    priority = payload.get("priority")
    name = payload.get("name")
    description = payload.get("description")
    strategy = payload.get("strategy")

    sets = []
    params: dict = {"id": group_id}
    if name is not None:
        sets.append("name = :name")
        params["name"] = name
    if description is not None:
        sets.append("description = :description")
        params["description"] = description
    if strategy is not None:
        sets.append("strategy = :strategy")
        params["strategy"] = strategy
    if agent_slugs is not None:
        sets.append("agent_slugs = :agent_slugs::jsonb")
        params["agent_slugs"] = json.dumps(agent_slugs)
    if tool_acl is not None:
        sets.append("tool_acl = :tool_acl::jsonb")
        params["tool_acl"] = json.dumps(tool_acl)
    if enabled is not None:
        sets.append("enabled = :enabled")
        params["enabled"] = enabled
    if priority is not None:
        sets.append("priority = :priority")
        params["priority"] = priority

    if not sets:
        raise HTTPException(status_code=400, detail="No fields to update")

    sets.append("updated_at = now()")
    sql = f"UPDATE agentportcore.parallel_groups_v20 SET {', '.join(sets)} WHERE id = :id RETURNING *"

    async with db_manager.session() as db:
        row = (await db.execute(text(sql), params)).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"parallel_group {group_id} not found")

    try:
        from agentportcore.engine.config_loader import trigger_pg_notify
        await trigger_pg_notify()
    except Exception:
        pass

    return dict(row)


@router.get("/agent-prompts")
async def list_agent_prompts(_=Depends(require_min_role("ops"))):
    async with db_manager.session() as db:
        rows = (await db.execute(text(
            "SELECT id, agent_slug, system_prompt AS prompt_template, "
            "swarm_enabled AS is_active, updated_at "
            "FROM agentportcore.agent_prompts_v20 ORDER BY agent_slug ASC"
        ))).mappings().all()
        return [dict(r) for r in rows]


@router.put("/agent-prompts/{prompt_id}")
async def update_agent_prompt(prompt_id: str, payload: dict, _=Depends(require_system_action("config:manage"))):
    prompt_template = payload.get("prompt_template")
    is_active = payload.get("is_active")

    sets = []
    params: dict = {"id": prompt_id}
    if prompt_template is not None:
        sets.append("system_prompt = :system_prompt")
        params["system_prompt"] = prompt_template
    if is_active is not None:
        sets.append("swarm_enabled = :swarm_enabled")
        params["swarm_enabled"] = is_active

    if not sets:
        raise HTTPException(status_code=400, detail="No fields to update")

    sets.append("updated_at = now()")
    sql = (
        "UPDATE agentportcore.agent_prompts_v20 SET "
        + ", ".join(sets)
        + " WHERE id = :id "
        + "RETURNING id, agent_slug, system_prompt AS prompt_template, "
        + "swarm_enabled AS is_active, updated_at"
    )

    async with db_manager.session() as db:
        row = (await db.execute(text(sql), params)).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"agent_prompt {prompt_id} not found")

    try:
        from agentportcore.engine.config_loader import trigger_pg_notify
        await trigger_pg_notify()
    except Exception:
        pass

    return dict(row)


# ═══════════════════════════════════════════════════════════
# MCP (Model Context Protocol) 端点 — Streamable HTTP
# ═══════════════════════════════════════════════════════════


@router.get("/protocol")
async def protocol_info():
    """返回 AgentPortCore 支持的协议栈版本信息"""
    settings = get_settings()
    return JSONResponse(
        content={
            "version": "1.1.0",
            "deep_agents": "optional (pip install agentportcore[deep])",
            "agent_flow_mode": "v1.1.0 new: Agent-Flow deterministic flow + Bounded Collaboration",
            "protocols": {
                "ag-ui": {
                    "enabled": settings.agui_enabled,
                    "spec_version": "2025-03-26",
                    "endpoints": [
                        "/v1/runs/{run_id}/events/ag-ui",
                    ],
                },
                "mcp": {
                    "enabled": settings.mcp_enabled,
                    "spec_version": "2025-03-26",
                    "transport": settings.mcp_server_transport,
                    "endpoints": [
                        "POST /mcp",
                        "GET /mcp/tools",
                        "GET /mcp/resources",
                        "GET /mcp/prompts",
                    ],
                },
                "a2a": {
                    "enabled": settings.a2a_enabled,
                    "spec_version": "2025-03-26",
                    "endpoints": [
                        "GET /a2a/.well-known/agent.json",
                        "POST /a2a",
                        "GET /a2a/agents",
                    ],
                },
            },
        }
    )


# ═══════════════════════════════════════════════════════════
# DAG 恢复与 LLM 重规划端点
# ═══════════════════════════════════════════════════════════


@router.get("/scheduler/stats")
async def scheduler_stats(_=Depends(require_min_role("ops"))):
    from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler as _scheduler

    stats = _scheduler.stats()
    stats["uptime_seconds"] = time() - START_TIME
    return JSONResponse(content=stats)


@router.post("/scheduler/leases/reconcile")
async def scheduler_reconcile_leases(_=Depends(require_system_action("config:manage"))):
    try:
        reconciled = await reconcile_expired_run_leases()
        metrics.incr("lease_reconcile_triggered")
        return JSONResponse(content={"reconciled_run_ids": reconciled, "count": len(reconciled)})
    except Exception as exc:
        return JSONResponse(
            status_code=503,
            content={"reconciled_run_ids": [], "count": 0, "reason": f"database unavailable: {exc}"},
        )


@router.get("/audit/events")
async def audit_events(
    actor_id: str | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    limit: int = 100,
    _=Depends(require_system_action("audit:view")),
):
    events = audit_logger.list(
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        limit=limit,
    )
    return JSONResponse(content={"events": [e.to_dict() for e in events], "count": len(events)})


@router.get("/audit/security")
async def audit_security_events(limit: int = 50, _=Depends(require_system_action("audit:view"))):
    events = audit_logger.security_events(limit=limit)
    return JSONResponse(content={"security_events": [e.to_dict() for e in events], "count": len(events)})


@router.get("/audit/logs")
async def audit_logs_query(
    tenant_id: str | None = None,
    uid: str | None = None,
    event_type: str | None = None,
    layer: str | None = Query(default=None, description="rbac|rebac|abac|infra"),
    resource_type: str | None = None,
    action: str | None = None,
    limit: int = 100,
    offset: int = 0,
    _=Depends(require_system_action("audit:view")),
):
    """7.9 审计日志落库查询 (分层归因), 受 audit:view 保护; 仅追加写, 无 update/delete."""
    from agentportcore.engine.infrastructure.postgres.audit_repository import AuditRepository

    rows, total = await AuditRepository().list(
        tenant_id=tenant_id, uid=uid, event_type=event_type, layer=layer,
        resource_type=resource_type, action=action, limit=limit, offset=offset,
    )
    items = [
        {
            "id": r.id, "event_type": r.event_type, "tenant_id": r.tenant_id,
            "uid": r.uid, "resource_type": r.resource_type, "resource_id": r.resource_id,
            "action": r.action, "result": r.result, "layer": r.layer,
            "metadata": r.metadata_json, "ip": r.ip,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return JSONResponse(content={"items": items, "total": total, "limit": limit, "offset": offset})


@router.post("/tenants/{tenant_id}/api-key/rotate")
async def rotate_tenant_api_key(tenant_id: str, user=Depends(require_min_role("admin"))):
    """7.10 轮换 tenant api_key: 新 key 写入 secondary 槽, 旧 key 过渡期内仍有效 (双 key)."""
    from agentportcore.engine.domain.stable.services.key_rotation_service import (
        rotate_tenant_api_key as _rotate,
    )
    try:
        new_key = await _rotate(tenant_id, getattr(user, "uid", None))
    except KeyError:
        raise HTTPException(status_code=404, detail="tenant not found")
    return JSONResponse(content={"api_key": new_key, "message": "new key issued; old key still valid until /promote (dual-key window)"})


@router.post("/tenants/{tenant_id}/api-key/promote")
async def promote_tenant_api_key(tenant_id: str, user=Depends(require_min_role("admin"))):
    """7.10 提升 secondary 为 primary 并清空 secondary, 旧 key 立即失效."""
    from agentportcore.engine.domain.stable.services.key_rotation_service import (
        promote_tenant_api_key as _promote,
    )
    try:
        await _promote(tenant_id, getattr(user, "uid", None))
    except KeyError:
        raise HTTPException(status_code=404, detail="tenant not found")
    return JSONResponse(content={"ok": True, "message": "secondary promoted to primary; old key invalidated"})


@router.get("/tokens/stats")
async def token_stats(_=Depends(require_min_role("ops"))):
    total = _get_token_budget_mgr().get_total_usage()
    budgets = {
        rid: {
            "limit": b.limit,
            "input_tokens": b.input_tokens,
            "output_tokens": b.output_tokens,
            "remaining": b.remaining(),
            "model_breakdown": b.model_breakdown,
        }
        for rid, b in _get_token_budget_mgr()._budgets.items()
    }
    return JSONResponse(
        content={
            "total_usage": total,
            "tracked_runs": len(_get_token_budget_mgr()._budgets),
            "budgets": budgets,
        }
    )


@router.get("/tokens/runs/{run_id}")
async def token_run_usage(run_id: str):
    budget = _get_token_budget_mgr().get_budget(run_id)
    if budget is None:
        raise HTTPException(status_code=404, detail=f"no token budget tracked for run {run_id}")
    return JSONResponse(
        content={
            "run_id": run_id,
            "limit": budget.limit,
            "input_tokens": budget.input_tokens,
            "output_tokens": budget.output_tokens,
            "remaining": budget.remaining(),
            "model_breakdown": budget.model_breakdown,
        }
    )


@router.get("/tokens/cost/{run_id}")
async def token_cost(run_id: str):
    report = _get_token_budget_mgr().estimate_cost(run_id)
    return JSONResponse(
        content={
            "run_id": report.run_id,
            "input_tokens": report.input_tokens,
            "output_tokens": report.output_tokens,
            "total_tokens": report.total_tokens,
            "estimated_cost_usd": round(report.estimated_cost_usd, 6),
        }
    )


@router.post("/tokens/runs/{run_id}/record")
async def token_record(run_id: str, req: dict):
    input_tokens = int(req.get("input_tokens", 0))
    output_tokens = int(req.get("output_tokens", 0))
    model = str(req.get("model", ""))
    ok = _get_token_budget_mgr().record_usage(run_id, input_tokens, output_tokens, model)
    return JSONResponse(
        content={
            "run_id": run_id,
            "recorded": True,
            "within_budget": ok,
            "remaining": _get_token_budget_mgr().get_budget(run_id).remaining(),
        }
    )


@router.get("/security/tools/{tool_name}")
async def security_tool_status(tool_name: str):
    from agentportcore.engine.domain.value_objects.tool_security_gateway import tool_security_gateway

    info = {
        "tool_name": tool_name,
        "in_allowlist": tool_name in tool_security_gateway._allowlist if tool_security_gateway._allowlist else None,
        "in_denylist": tool_name in tool_security_gateway._denylist,
        "requires_approval": tool_name in tool_security_gateway._require_approval_tools,
        "has_schema": tool_name in tool_security_gateway._tool_schemas,
    }
    return JSONResponse(content=info)


# ═══════════════════════════════════════════════════════════
# Phase 1 新增：IETF Step Trace + 三层 HITL 治理端点
# ═══════════════════════════════════════════════════════════


@router.post("/governance/assess")
async def governance_assess(req: dict):
    from agentportcore.engine.domain.stable import governance

    tool_name = req.get("tool_name", "")
    tool_args = req.get("tool_args") or {}
    complexity_level = req.get("complexity_level")
    result = governance.assess_tool(tool_name, tool_args)
    payload = {
        "risk_level": result.risk_level.name,
        "tool_name": result.tool_name,
        "requires_approval": result.requires_approval,
        "requires_review": result.requires_review,
        "reason": result.reason,
        "threshold": result.threshold,
        "metadata": result.metadata,
    }
    if complexity_level:
        payload["complexity_risk"] = governance.assess_agent_complexity(
            complexity_level, req.get("agent_slug", "unknown")
        ).name
    metrics.incr("governance_assessments", labels={"risk": result.risk_level.name})
    return JSONResponse(content=payload)


@router.get("/governance/tools/{tool_name}")
async def governance_tool_risk(tool_name: str):
    from agentportcore.engine.domain.stable import governance

    result = governance.assess_tool(tool_name, {})
    return JSONResponse(
        content={
            "tool_name": tool_name,
            "risk_level": result.risk_level.name,
            "requires_approval": result.requires_approval,
            "reason": result.reason,
        }
    )


# ═══════════════════════════════════════════════════════════
# Phase 1 新增：Skill Marketplace + Agent Manifest 端点
# ═══════════════════════════════════════════════════════════


@router.get("/skills")
async def list_skills(source: str | None = None, include_inactive: bool = False):
    from agentportcore.engine.application.use_cases.skill_market import skill_market

    skills = await skill_market.list_all(source=source, include_inactive=include_inactive)
    return JSONResponse(
        content={
            "skills": [
                {
                    "id": s.id,
                    "skill_id": s.skill_id,
                    "name": s.name,
                    "description": s.description,
                    "source": s.source,
                    "risk_level": s.risk_level,
                    "requires_approval": s.requires_approval,
                    "is_active": s.is_active,
                }
                for s in skills
            ],
            "count": len(skills),
        }
    )


@router.post("/skills/register")
async def register_skill(
    req: dict,
    _=Depends(require_system_action("config:manage")),
    current_user=Depends(get_current_user),
):
    from agentportcore.engine.application.use_cases.skill_market import SkillManifest, skill_market
    from agentportcore.engine.infrastructure.authz.skill_authz import ensure_skill_grants

    manifest = SkillManifest(
        skill_id=req.get("skill_id", ""),
        name=req.get("name", ""),
        description=req.get("description", ""),
        source=req.get("source", "external"),
        input_schema=req.get("input_schema", {}),
        output_schema=req.get("output_schema", {}),
        required_permissions=req.get("required_permissions", []),
        risk_level=int(req.get("risk_level", 0)),
        requires_approval=bool(req.get("requires_approval", False)),
    )
    sid = await skill_market.register(manifest)
    # P0-b: skill 资源接入统一授权 — 注册者 owner + 同租户成员 member
    await ensure_skill_grants(manifest.skill_id, current_user.uid, current_user.tenant_id)
    metrics.incr("skill_registrations")
    return JSONResponse(content={"skill_id": manifest.skill_id, "id": sid, "registered": True})


@router.patch("/skills/{skill_id}")
async def toggle_skill(skill_id: str, req: dict, _=Depends(require_system_action("config:manage"))):
    from agentportcore.engine.application.use_cases.skill_market import skill_market

    is_active = bool(req.get("is_active", True))
    record = await skill_market.toggle_active(skill_id, is_active)
    if record is None:
        raise HTTPException(status_code=404, detail=f"skill {skill_id} not found")
    return JSONResponse(
        content={
            "skill_id": record.skill_id,
            "is_active": record.is_active,
            "toggled": True,
        }
    )


@router.delete("/skills/{skill_id}")
async def unregister_skill(skill_id: str, _=Depends(require_system_action("config:manage"))):
    from agentportcore.engine.application.use_cases.skill_market import skill_market

    ok = await skill_market.unregister(skill_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"skill {skill_id} not found")
    return JSONResponse(content={"skill_id": skill_id, "unregistered": True})


@router.get("/manifests")
async def list_manifests(uid: str | None = None):
    from agentportcore.engine.application.use_cases.manifest_service import list_manifests

    manifests = await list_manifests(uid=uid)
    return JSONResponse(
        content={
            "manifests": [
                {
                    "agent_id": m.agent_id,
                    "uid": m.uid,
                    "name": m.name,
                    "version": m.version,
                    "description": m.description,
                    "risk_level": m.risk_level,
                    "memory_scope": m.memory_scope,
                    "capabilities": m.capabilities,
                    "tools": m.tools,
                }
                for m in manifests
            ],
            "count": len(manifests),
        }
    )


@router.post("/manifests/save")
async def save_manifest(req: dict, _=Depends(require_system_action("config:manage"))):
    from agentportcore.engine.application.use_cases.manifest_service import AgentManifestConfig, save_manifest

    config = AgentManifestConfig.from_dict(req)
    mid = await save_manifest(config)
    metrics.incr("manifest_saves")
    return JSONResponse(
        content={"agent_id": config.agent_id, "id": mid, "saved": True, "fingerprint": config.fingerprint()}
    )


@router.get("/manifests/{agent_id}")
async def get_manifest(agent_id: str, uid: str = "platform"):
    from agentportcore.engine.application.use_cases.manifest_service import load_manifest

    manifest = await load_manifest(agent_id, uid=uid)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"manifest for agent {agent_id} not found")
    return JSONResponse(
        content={
            "agent_id": manifest.agent_id,
            "uid": manifest.uid,
            "name": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "risk_level": manifest.risk_level,
            "memory_scope": manifest.memory_scope,
            "capabilities": manifest.capabilities,
            "tools": manifest.tools,
            "system_prompt": manifest.system_prompt,
            "config_json": manifest.config_json,
        }
    )


# ═══════════════════════════════════════════════════════════
# Phase 1 新增：Webhook 订阅端点
# ═══════════════════════════════════════════════════════════


@router.post("/webhooks/subscriptions")
async def create_webhook_subscription(req: dict, _=Depends(require_system_action("config:manage"))):
    from agentportcore.engine.interfaces.webhook.service import create_subscription

    sid = await create_subscription(
        uid=req.get("uid", "platform"),
        url=req.get("url", ""),
        event_types=req.get("event_types", ["run.completed", "run.failed"]),
        secret=req.get("secret"),
    )
    metrics.incr("webhook_subscriptions_created")
    return JSONResponse(content={"subscription_id": sid, "created": True})


@router.get("/webhooks/subscriptions")
async def list_webhook_subscriptions(event_type: str | None = None):
    from agentportcore.engine.infrastructure.webhook import list_active_subscriptions

    subs = await list_active_subscriptions(event_type=event_type)
    return JSONResponse(
        content={
            "subscriptions": [
                {
                    "id": s.id,
                    "uid": s.uid,
                    "url": s.url,
                    "event_types": s.event_types,
                    "has_secret": bool(s.secret),
                }
                for s in subs
            ],
            "count": len(subs),
        }
    )


@router.delete("/webhooks/subscriptions/{sub_id}")
async def delete_webhook_subscription(sub_id: str, uid: str = "platform", _=Depends(require_system_action("config:manage"))):
    from agentportcore.engine.interfaces.webhook.service import delete_subscription

    ok = await delete_subscription(sub_id, uid=uid)
    if not ok:
        raise HTTPException(status_code=404, detail=f"subscription {sub_id} not found")
    return JSONResponse(content={"subscription_id": sub_id, "deleted": True})


@router.post("/webhooks/test")
async def test_webhook(req: dict):
    from agentportcore.engine.infrastructure.webhook import deliver_webhook, list_active_subscriptions

    subs = await list_active_subscriptions(event_type="run.completed")
    results = []
    for sub in subs[:3]:
        did = await deliver_webhook(
            sub,
            run_id="test-run-id",
            event_type="run.test",
            payload={"test": True, "message": req.get("message", "hello from AgentPortCore")},
        )
        results.append({"subscription_id": sub.id, "delivery_id": did})
    return JSONResponse(content={"tested": len(results), "results": results})


# ═══════════════════════════════════════════════════════════
# 控制台用户管理 (user:view / user:manage)
# ═══════════════════════════════════════════════════════════


@router.get("/admin/users", response_model=list[UserResponse])
async def list_tenant_users(
    tenant_id: str = Query(..., description="租户 ID"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _=Depends(require_system_action("user:view")),
):
    repo = UserRepository()
    users = await repo.list_by_tenant(tenant_id, limit=limit, offset=offset)
    return [UserResponse.model_validate(u) for u in users]


@router.get("/admin/users/{uid}", response_model=UserResponse)
async def get_user_detail(uid: str, _=Depends(require_system_action("user:view"))):
    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return UserResponse.model_validate(user)


@router.patch("/admin/users/{uid}/role", response_model=UserResponse)
async def update_user_role(uid: str, role: str, _=Depends(require_system_action("user:manage"))):
    from agentportcore.engine.infrastructure.authz.token_revocation import revoke_user_tokens
    from agentportcore.engine.infrastructure.authz.user_sync import (
        sync_user_tenant_membership,
    )

    repo = UserRepository()
    user = await repo.update_role(uid, role)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    await sync_user_tenant_membership(user.uid, user.tenant_id, user.role)
    # 角色变更 → 吊销该 uid 已签发 token, 闭合权限残留窗口 (7.8.9)
    await revoke_user_tokens(user.uid)
    return UserResponse.model_validate(user)


@router.patch("/admin/users/{uid}/active", response_model=UserResponse)
async def set_user_active(
    uid: str, is_active: bool, _=Depends(require_system_action("user:manage"))
):
    from agentportcore.engine.infrastructure.authz.token_revocation import revoke_user_tokens
    from agentportcore.engine.infrastructure.authz.user_sync import (
        purge_user_relationships,
        sync_user_tenant_membership,
    )

    repo = UserRepository()
    user = await repo.set_active(uid, is_active)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if is_active:
        await sync_user_tenant_membership(user.uid, user.tenant_id, user.role)
    else:
        # 禁用 → 清理该用户在 SpiceDB 的全部关系 tuple (含各资源 owner/member) (7.3.10)
        await purge_user_relationships(user.uid)
        # 禁用 → 吊销该 uid 已签发 token (7.8.9)
        await revoke_user_tokens(user.uid)
    return UserResponse.model_validate(user)


@router.delete("/admin/users/{uid}")
async def delete_user(uid: str, _=Depends(require_system_action("user:manage"))):
    from agentportcore.engine.infrastructure.authz.token_revocation import revoke_user_tokens
    from agentportcore.engine.infrastructure.authz.user_sync import (
        purge_user_relationships,
    )

    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    ok = await repo.soft_delete(uid)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found")
    # 删除 → 清理该用户在 SpiceDB 的全部关系 tuple (含各资源 owner/member) (7.3.10)
    await purge_user_relationships(uid)
    # 删除 → 吊销该 uid 已签发 token (7.8.9)
    await revoke_user_tokens(uid)
    return JSONResponse(content={"deleted": True, "uid": uid})