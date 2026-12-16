from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agentportcore.engine.agents.registry import agent_registry
from agentportcore.engine.agents.router import router as meta_router
from agentportcore.engine.agents.instance_selector import select_best_instances_for_agents
from agentportcore.engine.application.deps import db_manager, event_bus, metrics, scheduler, security_gateway
from agentportcore.engine.application.use_cases import run_service
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.roles import is_system_role
from agentportcore.engine.server.deps.auth import get_current_user
from agentportcore.engine.server.routers._shared import _err, make_sse_response, sse_stream
from agentportcore.engine.server.schemas import (
    AgentInfoResponse,
    AgentRegistrationRequest,
    AgentRegistrationResponse,
    FederationStatusResponse,
    PhaseSwitchesResponse,
    CancelRunResponse,
    CreateRunRequest,
    CreateRunResponse,
    CreateThreadRequest,
    CreateThreadResponse,
    ExecutionTreeNode,
    ExecutionTreeResponse,
    GraphStatsResponse,
    ListMessagesResponse,
    ListRunsByThreadResponse,
    RouteDecisionResponse,
    RouteIntentRequest,
    RunDetailResponse,
    RunResumeRequest,
    RunResumeResponse,
    SandboxSessionsResponse,
    WaveProgressResponse,
)
from agentportcore.engine.server.schemas.health_schemas import StandardError
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger
from sqlalchemy import Integer, func, select

router = APIRouter(tags=["core"])


def _actor_uid(current_user: Any) -> str:
    """从已认证用户提取服务端可信 uid (忽略请求体 uid, 防止身份冒充)."""
    return getattr(current_user, "uid", "") or ""


def _is_system_actor(current_user: Any) -> bool:
    """系统角色 (super_admin/ops/support) 跨租户可观测, 绕过资源级归属门控."""
    return is_system_role(getattr(current_user, "role", "") or "")


def _raise_security_gate_failed(result: Any) -> None:
    reason = result.details.get("reason") if isinstance(result.details, dict) else None
    status_code = 404 if reason in ("run_not_found", "conversation_not_found") else 403
    raise HTTPException(
        status_code=status_code,
        detail=StandardError(
            code="RESOURCE_FORBIDDEN" if status_code == 403 else "NOT_FOUND",
            message=f"security gate blocked at level {result.level}",
            detail=result.details if isinstance(result.details, dict) else None,
        ).model_dump(),
    )


async def _enforce_run_access(run_id: str, current_user: Any) -> None:
    if _is_system_actor(current_user):
        return
    uid = _actor_uid(current_user)
    if not uid:
        raise HTTPException(
            status_code=401,
            detail=StandardError(code="UNAUTHORIZED", message="missing authenticated user identity").model_dump(),
        )
    result = await security_gateway.verify_run_access(uid, run_id)
    if not result.passed:
        _raise_security_gate_failed(result)


async def _enforce_conversation_access(thread_id: str, current_user: Any) -> None:
    if _is_system_actor(current_user):
        return
    uid = _actor_uid(current_user)
    if not uid:
        raise HTTPException(
            status_code=401,
            detail=StandardError(code="UNAUTHORIZED", message="missing authenticated user identity").model_dump(),
        )
    result = await security_gateway.verify_conversation_access(uid, thread_id)
    if not result.passed:
        _raise_security_gate_failed(result)


async def _check_conversation_access(thread_id: str, current_user: Any) -> Any:
    """与 _enforce_conversation_access 相同的门控, 但对 conversation_not_found 返回 None.

    thread 采用懒创建 (首条消息才落库), 读消息时会话可能尚不存在, 此时应返回空列表
    而非 404, 避免前端并发加载历史时产生误报与审计噪音. 其余失败 (越权/项目不匹配)
    仍抛 HTTPException.
    """
    if _is_system_actor(current_user):
        return True
    uid = _actor_uid(current_user)
    if not uid:
        raise HTTPException(
            status_code=401,
            detail=StandardError(code="UNAUTHORIZED", message="missing authenticated user identity").model_dump(),
        )
    result = await security_gateway.verify_conversation_access(uid, thread_id)
    if result.passed:
        return result
    reason = result.details.get("reason") if isinstance(result.details, dict) else None
    if reason == "conversation_not_found":
        return None
    _raise_security_gate_failed(result)
    return None


@router.get("/agents", response_model=list[AgentInfoResponse])
async def list_agents() -> list[AgentInfoResponse]:
    results = []
    for info in agent_registry.get_all():
        agent_id = info.get("id", "")
        results.append(
            AgentInfoResponse(
                id=agent_id,
                agent_slug=info.get("agent_slug") or agent_id,
                name=info.get("name", ""),
                description=info.get("description", ""),
                capabilities=info.get("capabilities", []),
                supported_plan_levels=list(info.get("supported_plan_levels", ["direct"])),
                can_orchestrate=info.get("can_orchestrate", False),
                is_subagent_capable=info.get("is_subagent_capable", True),
                exposes_as_tool=info.get("exposes_as_tool", False),
                max_subagent_depth=int(info.get("max_subagent_depth", 0) or 0),
            )
        )
    return results


@router.post("/agents/registry", response_model=AgentRegistrationResponse)
async def register_agent(req: AgentRegistrationRequest, request: Request) -> AgentRegistrationResponse:
    from agentportcore.engine.agents.base import BaseAgent

    class _DynamicAgent(BaseAgent):
        name = req.name
        description = req.description
        capabilities = [c.capability for c in req.capabilities] if req.capabilities else []

        async def _build_graph(self, context: dict) -> Any:
            raise NotImplementedError("dynamic agent graph must be built by the provider")

    agent_registry.register(_DynamicAgent, agent_id=req.agent_id, enabled=req.enabled)
    metrics.incr("agent_registrations")
    agent_list = agent_registry.get_all()
    await meta_router.initialize(agent_list)
    return AgentRegistrationResponse(agent_id=req.agent_id, registered=True)


@router.delete("/agents/registry/{agent_id}")
async def unregister_agent(agent_id: str):
    ok = agent_registry.unregister(agent_id)
    if not ok:
        return _err("AGENT_NOT_FOUND", f"agent {agent_id} not found", status=404)
    agent_list = agent_registry.get_all()
    await meta_router.initialize(agent_list)
    return {"unregistered": True}


@router.get("/agents/registry/stats")
async def agent_registry_stats():
    return agent_registry.stats()


@router.post("/routes", response_model=RouteDecisionResponse)
async def route_intent(req: RouteIntentRequest, request: Request) -> RouteDecisionResponse:
    agents = req.agents or agent_registry.get_all()
    decision = await meta_router.route(req.query, agents)
    metrics.incr(
        "route_calls",
        labels={
            "strategy": decision.strategy,
            "complexity": decision.complexity_level,
            "complexity_source": decision.complexity_source,
        },
    )
    return RouteDecisionResponse(
        primary_agent=decision.primary_agent,
        plan=decision.plan,
        complexity_level=decision.complexity_level,
        sub_agents=decision.sub_agents,
        need_verify=decision.need_verify,
        complexity_confidence=decision.complexity_confidence,
        complexity_source=decision.complexity_source,
        instance_candidates=decision.instance_candidates,
    )


@router.get("/threads")
async def list_threads(
    uid: str | None = None,
    limit: int = 50,
    offset: int = 0,
    current_user=Depends(get_current_user),
):
    from agentportcore.engine.infrastructure.postgres.models import AgentRun, Conversation, Message
    from sqlalchemy import func as sa_func

    if not _is_system_actor(current_user):
        uid = _actor_uid(current_user) or uid

    try:
        async with db_manager.session() as session:
            stmt = select(Conversation).where(Conversation.is_deleted.is_(False))
            if uid:
                stmt = stmt.where(Conversation.uid == uid)
            stmt = stmt.order_by(Conversation.is_pinned.desc(), Conversation.pinned_at.desc().nullslast(), Conversation.updated_at.desc()).offset(offset).limit(limit)
            result = await session.execute(stmt)
            rows = result.scalars().all()

            thread_ids = [c.conversation_thread_id for c in rows]
            agent_map: dict[str, str] = {}
            msg_count_map: dict[str, int] = {}
            if thread_ids:
                run_stmt = (
                    select(AgentRun.conversation_thread_id, AgentRun.agent_slug)
                    .where(AgentRun.conversation_thread_id.in_(thread_ids))
                    .order_by(AgentRun.created_at.desc())
                )
                run_result = await session.execute(run_stmt)
                for tid, slug in run_result.all():
                    if tid not in agent_map:
                        agent_map[tid] = slug

                msg_stmt = (
                    select(Message.conversation_thread_id, sa_func.count(Message.id))
                    .where(Message.conversation_thread_id.in_(thread_ids))
                    .group_by(Message.conversation_thread_id)
                )
                msg_result = await session.execute(msg_stmt)
                for tid, cnt in msg_result.all():
                    msg_count_map[tid] = int(cnt)

            items = [
                {
                    "thread_id": c.conversation_thread_id,
                    "uid": c.uid,
                    "title": c.title or f"Thread-{c.conversation_thread_id[:8]}",
                    "project_id": c.project_id,
                    "agent_slug": agent_map.get(c.conversation_thread_id, ""),
                    "message_count": msg_count_map.get(c.conversation_thread_id, 0),
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                    "is_pinned": bool(c.is_pinned),
                    "pinned_at": c.pinned_at.isoformat() if c.pinned_at else None,
                }
                for c in rows
            ]
            return JSONResponse(content={"threads": items, "count": len(items)})
    except Exception as e:
        logger.warning(f"list_threads fallback: {e}")
        return JSONResponse(content={"threads": [], "count": 0})


@router.post("/threads", response_model=CreateThreadResponse)
async def create_thread(
    req: CreateThreadRequest,
    request: Request,
    current_user=Depends(get_current_user),
) -> CreateThreadResponse:
    _uid = _actor_uid(current_user) or req.uid
    if not _uid:
        raise HTTPException(
            status_code=401,
            detail=StandardError(code="UNAUTHORIZED", message="missing authenticated user identity").model_dump(),
        )
    thread_id = await run_service.create_conversation(uid=_uid, project_id=req.project_id, title=req.title)
    return CreateThreadResponse(thread_id=thread_id, uid=_uid)


@router.delete("/threads/{thread_id}")
async def delete_thread(thread_id: str, current_user=Depends(get_current_user)):
    await _enforce_conversation_access(thread_id, current_user)
    from agentportcore.engine.infrastructure.postgres.models import Conversation

    try:
        async with db_manager.session() as session:
            stmt = select(Conversation).where(Conversation.conversation_thread_id == thread_id)
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            if not row:
                return _err("THREAD_NOT_FOUND", f"thread {thread_id} not found", status=404)
            row.is_deleted = True
            await session.commit()
            return JSONResponse(content={"ok": True, "thread_id": thread_id})
    except Exception as e:
        logger.warning(f"delete_thread fallback: {e}")
        return JSONResponse(content={"ok": True, "thread_id": thread_id})


@router.post("/threads/{thread_id}/rename")
async def rename_thread(thread_id: str, body: dict, current_user=Depends(get_current_user)):
    await _enforce_conversation_access(thread_id, current_user)
    from agentportcore.engine.application.deps import conversation_repository

    title = (body.get("title") or "").strip()
    if not title:
        return _err("TITLE_REQUIRED", "title is required", status=400)
    ok = await conversation_repository.update_title(thread_id, title)
    if not ok:
        return _err("THREAD_NOT_FOUND", f"thread {thread_id} not found", status=404)
    return JSONResponse(content={"ok": True, "thread_id": thread_id, "title": title[:512]})


@router.post("/threads/{thread_id}/pin")
async def pin_thread(thread_id: str, body: dict, current_user=Depends(get_current_user)):
    await _enforce_conversation_access(thread_id, current_user)
    from agentportcore.engine.application.deps import conversation_repository

    pinned = bool(body.get("pinned", False))
    ok = await conversation_repository.update_pinned(thread_id, pinned)
    if not ok:
        return _err("THREAD_NOT_FOUND", f"thread {thread_id} not found", status=404)
    return JSONResponse(content={"ok": True, "thread_id": thread_id, "is_pinned": pinned})


@router.get("/runs")
async def list_runs(
    uid: str | None = None,
    status: str | None = None,
    thread_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    current_user=Depends(get_current_user),
):
    from agentportcore.engine.infrastructure.postgres.models import AgentRun
    from sqlalchemy import func

    if not _is_system_actor(current_user):
        uid = _actor_uid(current_user) or uid

    try:
        async with db_manager.session() as session:
            base = select(AgentRun)
            if uid:
                base = base.where(AgentRun.uid == uid)
            if status:
                base = base.where(AgentRun.status == status)
            if thread_id:
                base = base.where(AgentRun.conversation_thread_id == thread_id)

            count_stmt = select(func.count()).select_from(base.subquery())
            total = (await session.execute(count_stmt)).scalar() or 0

            stmt = base.order_by(AgentRun.created_at.desc()).offset(offset).limit(limit)
            result = await session.execute(stmt)
            rows = result.scalars().all()
            items = [
                {
                    "id": str(r.id),
                    "run_id": r.id,
                    "uid": r.uid,
                    "thread_id": r.conversation_thread_id,
                    "agent_slug": r.agent_slug,
                    "status": r.status,
                    "run_type": r.run_type,
                    "attempt_count": len(r.execution_history or []),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "started_at": r.started_at.isoformat() if r.started_at else None,
                    "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                    "duration_ms": round((r.finished_at - r.started_at).total_seconds() * 1000, 2)
                    if r.started_at and r.finished_at
                    else None,
                    "total_tokens": (r.token_usage or {}).get("total") if isinstance(r.token_usage, dict) else None,
                    "error_type": r.error_type,
                    "error_message": r.error_message,
                }
                for r in rows
            ]
            return JSONResponse(content={"runs": items, "total": total, "count": len(items)})
    except Exception as e:
        logger.warning(f"list_runs fallback: {e}")
        return JSONResponse(content={"runs": [], "total": 0, "count": 0})


@router.get("/stats/trend")
async def run_trend(days: int = 14):
    from agentportcore.engine.infrastructure.postgres.models import AgentRun

    try:
        async with db_manager.session() as session:
            since = datetime.now(UTC) - timedelta(days=days)
            stmt = (
                select(
                    func.date_trunc("day", AgentRun.created_at).label("day"),
                    func.count(AgentRun.id).label("total"),
                    func.sum(func.cast((AgentRun.status == "failed").__clause__(), Integer)).label("errors"),
                )
                .where(AgentRun.created_at >= since)
                .group_by("day")
                .order_by("day")
            )
            result = await session.execute(stmt)
            rows = result.all()
            day_map: dict[str, dict] = {}
            for row in rows:
                day_key = row.day.strftime("%m-%d") if row.day else ""
                day_map[day_key] = {"total": int(row.total), "errors": int(row.errors or 0)}

            labels = []
            totals = []
            errors = []
            for i in range(days - 1, -1, -1):
                d = datetime.now(UTC) - timedelta(days=i)
                key = d.strftime("%m-%d")
                labels.append(key)
                entry = day_map.get(key, {"total": 0, "errors": 0})
                totals.append(entry["total"])
                errors.append(entry["errors"])

            return JSONResponse(content={"labels": labels, "totals": totals, "errors": errors})
    except Exception as e:
        logger.warning(f"run_trend fallback: {e}")
        labels = []
        for i in range(days - 1, -1, -1):
            d = datetime.now(UTC) - timedelta(days=i)
            labels.append(d.strftime("%m-%d"))
        return JSONResponse(content={"labels": labels, "totals": [0] * days, "errors": [0] * days})


@router.post("/runs", response_model=CreateRunResponse)
async def create_run(
    req: CreateRunRequest,
    request: Request,
    current_user=Depends(get_current_user),
) -> CreateRunResponse:
    from agentportcore.engine.application.use_cases.run_service import extract_text_from_multimodal

    actor_uid = _actor_uid(current_user)
    effective_uid = actor_uid or req.uid or ""
    if not effective_uid:
        raise HTTPException(
            status_code=401,
            detail=StandardError(code="UNAUTHORIZED", message="missing authenticated user identity").model_dump(),
        )

    text_for_router = extract_text_from_multimodal(req.message) if isinstance(req.message, list) else (req.message or "")
    has_content = bool(text_for_router) or (isinstance(req.message, list) and len(req.message) > 0) or bool(req.content_blocks)
    if not has_content:
        return _err("MESSAGE_REQUIRED", "message or content_blocks is required", status=400)

    agent_slug_for_service: str | None = None
    via = "auto_route"
    decision: object | None = None
    _user_pref_slug = req.agent_slug if req.agent_slug and agent_registry.is_enabled(req.agent_slug) else None

    if req.instance_id is not None:
        agent_slug_for_service = None
        via = "instance"
    else:
        agent_list = agent_registry.get_all()
        if agent_list and text_for_router:
            if _user_pref_slug:
                agent_list_sorted = sorted(
                    agent_list,
                    key=lambda a: 0 if a.get("slug") == _user_pref_slug else 1,
                )
                decision = await meta_router.route(text_for_router, agent_list_sorted)
                if decision.primary_agent != _user_pref_slug:
                    logger.info(
                        f"[create_run] user pref {_user_pref_slug} overridden by meta_router → {decision.primary_agent}"
                    )
                via = "auto_route_pref"
            else:
                decision = await meta_router.route(text_for_router, agent_list)
                via = "auto_route"
            agent_slug_for_service = decision.primary_agent
        elif agent_list:
            agent_slug_for_service = _user_pref_slug or agent_list[0].get("slug", "ChatbotAgent")
            via = "fallback_agent"
        else:
            agent_slug_for_service = "ChatbotAgent"
            via = "fallback_chatbot"

    settings = get_settings()

    # 灰度总开关关闭时 canary/shadow 回退为 on：统一走双态编排主路径。
    # canary/shadow 分支代码完整保留，置 swarm_gray_enabled=True 即可重新启用灰度。
    _swarm_mode = settings.swarm_mode
    if not settings.swarm_gray_enabled and _swarm_mode in ("canary", "shadow"):
        _swarm_mode = "on"

    if _swarm_mode == "on" and agent_slug_for_service != "SwarmAgent":
        logger.info(
            f"[create_run] swarm_mode=on: overriding {agent_slug_for_service} → SwarmAgent"
        )
        agent_slug_for_service = "SwarmAgent"
        via = "swarm"

    if _swarm_mode == "canary" and agent_slug_for_service != "SwarmAgent":
        _canary_key = req.thread_id or req.run_id or effective_uid or "anon"
        _canary_bucket = abs(hash(_canary_key)) % 100
        _canary_pct = settings.swarm_canary_percent
        if _canary_bucket < _canary_pct:
            logger.info(
                f"[create_run] swarm_mode=canary({_canary_pct}%): "
                f"bucket={_canary_bucket} < {_canary_pct} → {agent_slug_for_service} → SwarmAgent"
            )
            agent_slug_for_service = "SwarmAgent"
            via = "swarm_canary"
        else:
            logger.info(
                f"[create_run] swarm_mode=canary({_canary_pct}%): "
                f"bucket={_canary_bucket} >= {_canary_pct} → keep {agent_slug_for_service}"
            )

    if _swarm_mode == "shadow" and agent_slug_for_service != "SwarmAgent":
        import asyncio as _asyncio

        async def _shadow_run_swarm(text: str, thread_id: str | None) -> None:
            try:
                from langchain_core.messages import HumanMessage
                from agentportcore.engine.agents.swarm.swarm import build_swarm_graph

                shadow = await build_swarm_graph()
                shadow_thread = f"shadow_{thread_id}" if thread_id else None
                result = await shadow.ainvoke(
                    {"messages": [HumanMessage(content=text)]},
                    config={"configurable": {"thread_id": shadow_thread}} if shadow_thread else {},
                )
                msgs = [str(m.content)[:80] for m in result.get("messages", [])]
                logger.info(
                    f"[shadow_swarm] shadow run complete — complexity={result.get('complexity_level')}, "
                    f"parallel_group={result.get('parallel_group_id')}, msgs={len(result.get('messages', []))}"
                )
                logger.debug(f"[shadow_swarm] messages preview: {msgs[:3]}")
            except Exception as e:
                logger.warning(f"[shadow_swarm] shadow run failed: {type(e).__name__}: {str(e)[:120]}")

        _shadow_text = text_for_router or (req.message if isinstance(req.message, str) else "")
        if _shadow_text.strip():
            _t = req.run_id or effective_uid or "anon"
            _asyncio.create_task(_shadow_run_swarm(_shadow_text, _t))
            logger.info(
                f"[create_run] swarm_mode=shadow: spawned background shadow run "
                f"(primary={agent_slug_for_service}, shadow_thread=shadow_{_t})"
            )

    merged_agent_context = dict(req.agent_context) if req.agent_context else {}

    if decision is not None and getattr(settings, "enable_instance_selector", True):
        try:
            slugs = [decision.primary_agent] + (decision.sub_agents or [])
            slugs = list(dict.fromkeys(s for s in slugs if s))
            if slugs:
                _sel_uid = effective_uid or "default-user"
                _sel_tenant_id = ""
                try:
                    from agentportcore.engine.server.middleware import get_current_tenant

                    _sel_tenant_id = getattr(get_current_tenant(), "tenant_id", "") or ""
                except Exception:
                    _sel_tenant_id = ""
                _sel_group_ids: list[str] = []
                try:
                    from agentportcore.engine.server.deps.knowledge_auth import (
                        _resolve_user_group_ids,
                    )

                    _sel_group_ids = await _resolve_user_group_ids(_sel_uid, _sel_tenant_id)
                except Exception:
                    _sel_group_ids = []
                instance_candidates_map = await select_best_instances_for_agents(
                    slugs,
                    uid=_sel_uid,
                    tenant_id=_sel_tenant_id,
                    group_ids=_sel_group_ids,
                )
                decision.instance_candidates = {
                    k: v.to_dict() for k, v in instance_candidates_map.items()
                }
                logger.debug(
                    f"[create_run] Layer B instance_candidates: {list(instance_candidates_map.keys())}"
                )
        except Exception as exc:
            logger.warning(f"[create_run] Layer B failed, continuing without: {exc}")

    merged_plan_type = req.plan_type
    merged_plan_data = dict(req.plan_data) if req.plan_data else {}

    if decision is not None and not req.plan_type:
        merged_plan_type = decision.plan
        merged_plan_data = {
            "complexity_level": decision.complexity_level,
            "sub_agents": decision.sub_agents,
            "need_verify": decision.need_verify,
            "confidence": decision.confidence,
            "strategy": decision.strategy,
            "complexity_confidence": decision.complexity_confidence,
            "complexity_source": decision.complexity_source,
            "instance_candidates": decision.instance_candidates,
            "user_query": text_for_router[:2000],
        }
        logger.info(
            f"[create_run] meta_router decision injected: "
            f"plan={merged_plan_type}, complexity={decision.complexity_level}, "
            f"source={decision.complexity_source}, conf={decision.complexity_confidence}, "
            f"sub_agents={decision.sub_agents}, need_verify={decision.need_verify}"
        )

    if req.metadata:
        if "kb_ids" in req.metadata:
            merged_agent_context.setdefault("kb_ids", req.metadata["kb_ids"])
        for mk, mv in req.metadata.items():
            if mk != "kb_ids" and mk not in merged_agent_context:
                merged_agent_context[mk] = mv

    try:
        from agentportcore.engine.domain.stable.services.query_router import route as _qr_route
        _qr = _qr_route(text_for_router or "")
        if _qr.intent != "default" and _qr.disabled_tools:
            merged_agent_context.setdefault("query_intent", _qr.intent)
            merged_agent_context.setdefault("disabled_tools", _qr.disabled_tools)
            merged_agent_context.setdefault("query_scene_hint", _qr.scene_hint)
            logger.info(
                f"[QueryRouter] intent={_qr.intent} conf={_qr.confidence:.2f} "
                f"→ disabled {len(_qr.disabled_tools)} tools: {_qr.disabled_tools}"
            )
    except Exception as _qr_exc:
        logger.debug(f"[QueryRouter] skipped: {_qr_exc}")

    result = await run_service.create_chat_run(
        uid=effective_uid,
        agent_slug=agent_slug_for_service,
        instance_id=req.instance_id,
        message=req.message,
        content_blocks=req.content_blocks,
        thread_id=req.thread_id,
        project_id=req.project_id,
        agent_context=merged_agent_context or None,
        plan_type=merged_plan_type,
        plan_data=merged_plan_data,
    )
    metrics.incr("runs_created", labels={"agent": agent_slug_for_service, "via": via})
    return CreateRunResponse(run_id=result.run_id, thread_id=result.thread_id, created=result.created, user_message_id=result.user_message_id)


@router.get("/runs/{run_id}", response_model=RunDetailResponse)
async def get_run(run_id: str, current_user=Depends(get_current_user)) -> RunDetailResponse:
    await _enforce_run_access(run_id, current_user)
    run = await run_service.get_run(run_id)
    if run is None:
        raise HTTPException(
            status_code=404, detail=StandardError(code="RUN_NOT_FOUND", message=f"run {run_id} not found").model_dump()
        )
    return RunDetailResponse(
        id=str(run["id"]),
        status=run["status"],
        run_type=run["run_type"],
        agent_slug=run["agent_slug"],
        thread_id=str(run["conversation_thread_id"]) if run.get("conversation_thread_id") else None,
        created_by_run_id=run.get("created_by_run_id"),
        started_at=run.get("started_at"),
        finished_at=run.get("completed_at"),
        execution_history=run.get("execution_history") or [],
        token_usage=run.get("token_usage") or {},
        error_type=run.get("error_type"),
        error_message=run.get("error_message"),
        planner_source=run.get("planner_source"),
        planner_reasoning=run.get("planner_reasoning"),
        build_strategy=run.get("build_strategy"),
        baseline_plan_id=run.get("baseline_plan_id"),
        baseline_similarity=run.get("baseline_similarity"),
    )


@router.post("/runs/{run_id}/cancel", response_model=CancelRunResponse)
async def cancel_run(run_id: str, current_user=Depends(get_current_user)) -> CancelRunResponse:
    await _enforce_run_access(run_id, current_user)
    ok = await run_service.cancel_run(run_id)
    if ok:
        metrics.incr("runs_cancelled")
    return CancelRunResponse(cancelled=ok)


@router.post("/runs/{run_id}/resume", response_model=RunResumeResponse)
async def resume_run(run_id: str, req: RunResumeRequest, current_user=Depends(get_current_user)) -> RunResumeResponse:
    await _enforce_run_access(run_id, current_user)
    run = await run_service.get_run(run_id)
    if run is None:
        raise HTTPException(
            status_code=404, detail=StandardError(code="RUN_NOT_FOUND", message=f"run {run_id} not found").model_dump()
        )

    from agentportcore.engine.infrastructure.postgres.models import TERMINAL_RUN_STATUSES

    if run.get("status") not in ("interrupted", "failed") or run.get("status") in TERMINAL_RUN_STATUSES:
        return RunResumeResponse(resumed=False, from_checkpoint=False, checkpoint_id=run.get("checkpoint_thread_id"))

    async with db_manager.session() as db:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun

        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
        fresh = result.scalar_one_or_none()
        if fresh:
            fresh.status = "queued"
            fresh.completed_at = None
            fresh.lease_expires_at = None
            fresh.owner_worker_id = None

    await scheduler.submit_run(run_id)
    metrics.incr("runs_resumed")
    return RunResumeResponse(
        resumed=True, from_checkpoint=True, checkpoint_id=fresh.checkpoint_thread_id if fresh else None
    )


@router.get("/runs/{run_id}/events")
async def stream_run_events(
    run_id: str,
    resume_from_seq: int | None = Query(
        default=None,
        description="断点恢复起始 seq 号，<=此值的事件会被过滤掉（重连场景使用）",
        ge=0,
    ),
    current_user=Depends(get_current_user),
) -> StreamingResponse:
    await _enforce_run_access(run_id, current_user)
    queue = await event_bus.subscribe_queue(run_id, resume_from_seq=resume_from_seq)

    async def generator():
        try:
            async for frame in sse_stream(queue, resume_from_seq=resume_from_seq):
                yield frame
        finally:
            await event_bus.unsubscribe(run_id, queue)

    return make_sse_response(generator())


@router.get("/threads/{thread_id}/runs", response_model=ListRunsByThreadResponse)
async def list_thread_runs(thread_id: str, current_user=Depends(get_current_user)) -> ListRunsByThreadResponse:
    await _enforce_conversation_access(thread_id, current_user)
    runs = await run_service.list_runs_by_thread(thread_id)
    return ListRunsByThreadResponse(
        runs=[
            RunDetailResponse(
                id=str(r.id),
                status=r.status,
                run_type=r.run_type,
                agent_slug=r.agent_slug,
                thread_id=str(r.conversation_thread_id) if r.conversation_thread_id else None,
                created_by_run_id=getattr(r, "created_by_run_id", None),
                started_at=r.started_at.isoformat() if r.started_at else None,
                finished_at=r.completed_at.isoformat() if r.completed_at else None,
                execution_history=r.execution_history or [],
                token_usage=getattr(r, "token_usage", None) or {},
                error_type=r.error_type,
                error_message=r.error_message,
            )
            for r in runs
        ]
    )


@router.get("/threads/{thread_id}/messages", response_model=ListMessagesResponse)
async def list_thread_messages(thread_id: str, current_user=Depends(get_current_user)) -> ListMessagesResponse:
    if await _check_conversation_access(thread_id, current_user) is None:
        return ListMessagesResponse(messages=[])
    messages = await run_service.list_messages(thread_id)
    return ListMessagesResponse(
        messages=[
            {
                "id": m.get("id"),
                "role": m.get("role"),
                "content": m.get("content"),
                "created_at": m.get("created_at"),
                "extra_metadata": m.get("extra_metadata") or {},
            }
            for m in messages
        ]
    )


@router.delete("/threads/{thread_id}/messages/{message_id}")
async def delete_thread_message(thread_id: str, message_id: int, current_user=Depends(get_current_user)):
    await _enforce_conversation_access(thread_id, current_user)
    ok = await run_service.delete_message(message_id)
    if not ok:
        return _err("MESSAGE_NOT_FOUND", f"message {message_id} not found", status=404)
    return JSONResponse(content={"ok": True, "message_id": message_id})


@router.post("/threads/{thread_id}/rollback")
async def rollback_thread(thread_id: str, body: dict, current_user=Depends(get_current_user)):
    await _enforce_conversation_access(thread_id, current_user)
    message_id = body.get("message_id")
    if message_id is None:
        return _err("MESSAGE_ID_REQUIRED", "message_id is required", status=400)
    try:
        message_id = int(message_id)
    except (TypeError, ValueError):
        return _err("INVALID_MESSAGE_ID", "message_id must be an integer", status=400)
    deleted = await run_service.rollback_thread(thread_id, message_id)
    return JSONResponse(content={"ok": True, "thread_id": thread_id, "deleted_count": deleted})


@router.get("/graph/stats", response_model=GraphStatsResponse)
async def graph_stats() -> GraphStatsResponse:
    from agentportcore.engine.agents.base import graph_registry

    stats = graph_registry.stats
    return GraphStatsResponse(
        total_cached=stats.get("entries", 0),
        hits=stats.get("hits", 0),
        misses=stats.get("misses", 0),
        hit_rate=stats.get("hit_rate", 0.0),
    )


@router.get("/sandbox/sessions", response_model=SandboxSessionsResponse)
async def list_sandbox_sessions() -> SandboxSessionsResponse:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    return SandboxSessionsResponse(sessions=sandbox_manager.list_sessions())


@router.get("/sandbox/sessions/{session_id}/status")
async def get_sandbox_session_status(session_id: str) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    status = sandbox_manager.get_session_status(session_id)
    if status is None:
        raise HTTPException(status_code=404, detail=f"sandbox session {session_id} not found")
    return status


@router.get("/sandbox/sessions/{session_id}/files")
async def list_sandbox_session_files(
    session_id: str,
    path: str = ".",
    recursive: bool = False,
) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    try:
        files = sandbox_manager.list_session_files(session_id, path, recursive=recursive)
        return {"session_id": session_id, "path": path, "files": files}
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/sandbox/sessions/{session_id}/files/content")
async def read_sandbox_session_file(
    session_id: str,
    path: str,
) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    try:
        content = sandbox_manager.read_session_file(session_id, path)
        return {"session_id": session_id, "path": path, "content": content}
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/sandbox/sessions/{session_id}")
async def destroy_sandbox_session(session_id: str) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    try:
        await sandbox_manager.destroy(session_id)
        return {"session_id": session_id, "destroyed": True}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/sandbox/sessions/{session_id}/files/content")
async def write_sandbox_session_file(
    session_id: str,
    path: str,
    body: dict,
) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    content = body.get("content", "")
    if not isinstance(content, str):
        raise HTTPException(status_code=400, detail="content must be a string")
    try:
        return sandbox_manager.write_session_file(session_id, path, content)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/sandbox/sessions/{session_id}/files/upload")
async def upload_sandbox_session_file(
    session_id: str,
    path: str,
    file: UploadFile,
    overwrite: bool = True,
) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    data = await file.read()
    try:
        return sandbox_manager.upload_session_file(session_id, path, data, overwrite=overwrite)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/sandbox/sessions/{session_id}/files")
async def delete_sandbox_session_file(session_id: str, path: str) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    try:
        return sandbox_manager.delete_session_file(session_id, path)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/sandbox/sessions/{session_id}/files/download")
async def download_sandbox_session_file(session_id: str, path: str):
    import urllib.parse

    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager
    from fastapi.responses import Response

    try:
        data, filename = sandbox_manager.download_session_file(session_id, path)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    safe_name = urllib.parse.quote(filename)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{safe_name}"},
    )


@router.get("/sandbox/sessions/{session_id}/history")
async def get_sandbox_session_history(
    session_id: str,
    offset: int = 0,
    limit: int = 50,
    newest_first: bool = True,
) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    try:
        return sandbox_manager.get_session_history(session_id, offset=offset, limit=limit, newest_first=newest_first)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/sandbox/sessions/{session_id}/execute")
async def execute_sandbox_command(
    session_id: str,
    body: dict,
    current_user=Depends(get_current_user),
) -> dict:
    """执行 sandbox 命令。命令输出通过已订阅的 SSE events stream 实时推送。

    7.12: execute 增加调用方所有权校验, 仅会话 owner (或被授权者) 可执行.
    """
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager
    from agentportcore.engine.server.middleware import get_current_tenant

    command = body.get("command", "").strip()
    timeout = int(body.get("timeout", 180))
    if not command:
        raise HTTPException(status_code=400, detail="command is required")
    if session_id not in sandbox_manager._sessions:
        raise HTTPException(status_code=404, detail=f"sandbox session {session_id} not found")

    caller_uid = getattr(current_user, "uid", "")
    caller_tenant = ""
    try:
        caller_tenant = getattr(get_current_tenant(), "tenant_id", "")
    except Exception:
        caller_tenant = ""

    try:
        rc, stdout, stderr = await sandbox_manager.execute(
            session_id, command, timeout=timeout,
            caller_uid=caller_uid, caller_tenant=caller_tenant,
        )
        return {
            "exit_code": rc,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_len": len(stdout),
            "stderr_len": len(stderr),
        }
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/sandbox/sessions/{session_id}/events")
async def stream_sandbox_events(
    session_id: str,
    resume_from_seq: int | None = Query(
        default=None,
        description="断点恢复起始 seq 号，<=此值的事件会被过滤掉（重连场景使用）",
        ge=0,
    ),
) -> StreamingResponse:
    from agentportcore.engine.application.deps import event_bus
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    if session_id not in sandbox_manager._sessions:
        raise HTTPException(status_code=404, detail=f"sandbox session {session_id} not found")

    queue = await event_bus.subscribe_queue(f"sandbox:{session_id}", resume_from_seq=resume_from_seq)

    async def generator():
        try:
            async for frame in sse_stream(
                queue,
                resume_from_seq=resume_from_seq,
                on_connect="connected",
                on_connect_payload={"session_id": session_id, "type": "sandbox_events_connected"},
            ):
                yield frame
        finally:
            await event_bus.unsubscribe(f"sandbox:{session_id}", queue)

    return make_sse_response(generator())


@router.post("/sandbox/sessions/{session_id}/files/rename")
async def rename_sandbox_session_file(session_id: str, body: dict) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    from_path = body.get("from", "")
    to_path = body.get("to", "")
    if not from_path or not to_path:
        raise HTTPException(status_code=400, detail="both 'from' and 'to' are required")
    try:
        return sandbox_manager.rename_session_file(session_id, from_path, to_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/sandbox/sessions/{session_id}/files/new")
async def create_sandbox_session_file(session_id: str, body: dict) -> dict:
    from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager

    path = body.get("path", "")
    content = body.get("content", "")
    is_dir = body.get("is_directory", False)
    if not path:
        raise HTTPException(status_code=400, detail="'path' is required")
    try:
        if is_dir:
            return sandbox_manager.create_session_directory(session_id, path)
        return sandbox_manager.create_session_file(session_id, path, content)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/runs/{run_id}/events/ag-ui")
async def stream_run_events_agui(
    run_id: str,
    resume_from_seq: int | None = None,
    current_user=Depends(get_current_user),
):
    """AG-UI 标准事件流（SSE）"""
    await _enforce_run_access(run_id, current_user)
    from agentportcore.engine.protocol.ag_ui import agui_event_bus, to_agui_event

    async def event_generator():
        from agentportcore.engine.application.use_cases import run_service as _run_svc
        from agentportcore.engine.protocol.ag_ui import AGUIEvent as _AGUIEvent

        run = await _run_svc.get_run(run_id)
        terminal_statuses = {"completed", "failed", "cancelled", "interrupted"}
        if run and run.status in terminal_statuses:
            final_state_map = {
                "completed": ("run_completed", "completed"),
                "failed": ("run_failed", "failed"),
                "cancelled": ("run_cancelled", "canceled"),
                "interrupted": ("run_failed", "failed"),
            }
            _, task_state = final_state_map.get(run.status, ("run_completed", "completed"))
            agui = _AGUIEvent(
                event_type="task.status-update",
                data={
                    "taskId": run_id,
                    "traceId": run_id,
                    "task": {"state": task_state},
                    "output_preview": getattr(run, "output_preview", None) or "",
                    "error": run.error_message if run.status == "failed" else None,
                },
                event_id="0",
            )
            yield agui.to_sse()
            return

        queue = await event_bus.subscribe_queue(run_id)
        trace_id = run_id
        seq = agui_event_bus.get_seq(run_id)
        effective_resume = resume_from_seq

        try:
            if effective_resume and effective_resume > seq:
                effective_resume = None

            while True:
                event = await queue.get()
                if effective_resume and agui_event_bus.get_seq(run_id) <= effective_resume:
                    continue

                agui = to_agui_event(
                    event.event_type,
                    event.payload,
                    run_id=run_id,
                    thread_id=event.thread_id,
                    trace_id=trace_id,
                )
                agui.event_id = str(agui_event_bus.next_seq(run_id))
                yield agui.to_sse()

                if event.event_type in ("run_completed", "run_failed", "run_cancelled", "run_interrupted"):
                    break
        finally:
            await event_bus.unsubscribe(run_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            "X-AGUI-Protocol": "2025-03-26",
        },
    )


@router.post("/runs/{run_id}/replan")
async def replan_dag_run(run_id: str, current_user=Depends(get_current_user)):
    """手动触发 DAG 重规划（调试/运维用）"""
    await _enforce_run_access(run_id, current_user)
    from agentportcore.engine.infrastructure.postgres.dag_persistence import load_dag_state

    state = await load_dag_state(run_id)
    if not state.get("plan"):
        return _err("NO_DAG_PLAN", "run has no DAG plan", status=400)

    nodes = state["plan"].get("nodes", [])
    completed = {nid: "" for nid, n in state["nodes"].items() if n.get("state") == "completed"}
    failed_nodes = [nid for nid, n in state["nodes"].items() if n.get("state") == "failed"]

    from agentportcore.engine.application.use_cases.llm_replan import handle_node_failure_with_replan

    result = await handle_node_failure_with_replan(
        failed_node_id=failed_nodes[0] if failed_nodes else "unknown",
        failed_error="manual_replan_trigger",
        original_dag_nodes=nodes,
        completed_results=completed,
    )

    return JSONResponse(
        content={
            "success": result.success,
            "reason": result.reason,
            "new_nodes_count": len(result.new_nodes),
            "new_waves_count": len(result.new_waves),
        }
    )


@router.get("/runs/{run_id}/dag-state")
async def get_dag_state(run_id: str, current_user=Depends(get_current_user)):
    """获取 Run 的 DAG 执行状态（持久化状态）"""
    await _enforce_run_access(run_id, current_user)
    from agentportcore.engine.infrastructure.postgres.dag_persistence import load_dag_state

    state = await load_dag_state(run_id)
    return JSONResponse(content=state)


@router.get("/runs/{run_id}/events/replay")
async def replay_run_events(
    run_id: str,
    from_seq: int = Query(default=0, ge=0),
    event_type: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    current_user=Depends(get_current_user),
):
    """回放 Run 的事件流（replay / debug 用）.

    数据源: PgPersistentEventBus (run_events 表) 或 MemoryEventBus (内存历史)
    """
    from agentportcore.engine.application.deps import event_bus as _eb

    await _enforce_run_access(run_id, current_user)
    raw = await _eb.replay_events(run_id, from_seq=from_seq)

    if event_type:
        raw = [e for e in raw if e.get("event_type") == event_type]
    if limit < len(raw):
        raw = raw[:limit]

    dag_events = [e for e in raw if e.get("event_type", "").startswith("dag_")]
    gc_events = [e for e in raw if e.get("event_type", "").startswith("group_chat_")]

    return JSONResponse(
        content={
            "run_id": run_id,
            "from_seq": from_seq,
            "total_events": len(raw),
            "dag_events_count": len(dag_events),
            "group_chat_events_count": len(gc_events),
            "events": raw,
        }
    )


@router.get("/runs/{run_id}/execution-tree", response_model=ExecutionTreeResponse)
async def get_execution_tree(
    run_id: str,
    depth: int = Query(default=5, ge=1, le=20),
    current_user=Depends(get_current_user),
) -> ExecutionTreeResponse:
    """Run 执行树追溯 — 父 Run → 子 Run 链 + subagent 线程关联.

    查询优先级:
    1. agent_runs 表 execution_tree JSONB （Postgres 有数据时）
    2. DagSessionAdapter 内存态 fallback （开发模式无 Postgres）
    """
    await _enforce_run_access(run_id, current_user)
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    response = ExecutionTreeResponse(run_id=run_id, depth_limit=depth)

    try:
        from agentportcore.engine.infrastructure.postgres.models import AgentRun
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run is not None:
                response.run_type = getattr(run, "run_type", None)
                response.status = getattr(run, "status", None)
                response.agent_slug = getattr(run, "agent_slug", None)
                exec_tree = getattr(run, "execution_tree", None) or {}
                response.children = [
                    ExecutionTreeNode(**child) if isinstance(child, dict) else ExecutionTreeNode(run_id=str(child))
                    for child in exec_tree.get("child_runs", [])
                ]
                response.subagent_threads = exec_tree.get("subagent_threads", [])
                response.parent_run_id = exec_tree.get("parent_run_id")
                response.replan_round = exec_tree.get("replan_round", 0)
                response.dag_nodes = exec_tree.get("dag_nodes", {})
    except Exception as exc:
        response.pg_fallback = str(exc)[:120]

    return response


@router.get("/runs/{run_id}/wave-progress", response_model=WaveProgressResponse)
async def get_wave_progress(run_id: str, current_user=Depends(get_current_user)) -> WaveProgressResponse:
    """DAG 当前 wave 进度 — 已完成/进行中/待执行节点.

    数据源: agent_runs.execution_tree.dag_nodes + plan_data.waves
    """
    await _enforce_run_access(run_id, current_user)
    from agentportcore.engine.infrastructure.postgres.dag_persistence import load_dag_state

    state = await load_dag_state(run_id)
    plan = state.get("plan") or {}
    nodes = state.get("nodes") or {}
    waves = plan.get("waves") or []

    completed = [nid for nid, info in nodes.items() if info.get("state") == "completed"]
    failed = [nid for nid, info in nodes.items() if info.get("state") == "failed"]
    running = [nid for nid, info in nodes.items() if info.get("state") == "running"]
    pending = [nid for nid, info in nodes.items() if info.get("state") in ("pending", None)]

    total_waves = len(waves)
    current_wave = 0
    for i, wave in enumerate(waves):
        wave_nodes = wave if isinstance(wave, list) else wave.get("nodes", [])
        wave_states = [nodes.get(n, {}).get("state") for n in wave_nodes]
        if all(s == "completed" for s in wave_states) and wave_nodes:
            current_wave = i + 1
        elif any(s in ("running", "pending") for s in wave_states):
            current_wave = i
            break

    return WaveProgressResponse(
        run_id=run_id,
        total_nodes=len(nodes),
        completed_count=len(completed),
        failed_count=len(failed),
        running_count=len(running),
        pending_count=len(pending),
        total_waves=total_waves,
        current_wave=current_wave,
        progress_pct=round(len(completed) / max(len(nodes), 1) * 100, 1),
        completed_nodes=completed,
        failed_nodes=failed,
        running_nodes=running,
        pending_nodes=pending,
    )


_flow_instances: dict[str, dict[str, Any]] = {}


@router.get("/runs/{run_id}/steps")
async def list_run_steps(run_id: str, current_user=Depends(get_current_user)):
    await _enforce_run_access(run_id, current_user)
    from agentportcore.engine.infrastructure.observability.step_tracer import list_run_steps

    steps = await list_run_steps(run_id)
    return JSONResponse(
        content={
            "run_id": run_id,
            "steps": [
                {
                    "id": s.id,
                    "step_order": s.step_order,
                    "step_type": s.step_type,
                    "agent_id": s.agent_id,
                    "status": s.status,
                    "latency_ms": s.latency_ms,
                    "tokens_input": s.tokens_input,
                    "tokens_output": s.tokens_output,
                    "started_at": s.started_at,
                    "ended_at": s.ended_at,
                    "error_message": s.error_message,
                }
                for s in steps
            ],
            "count": len(steps),
        }
    )

@router.get("/dynamic/plan-memory/stats")
async def plan_memory_stats():
    """Phase 5: PlanMemory 状态查询."""
    try:
        from agentportcore.engine.domain.dynamic.services.plan_memory import get_plan_memory
        pm = get_plan_memory()
        if pm is None:
            return {"enabled": False, "stats": {}}
        return {"enabled": True, "stats": await pm.stats()}
    except Exception as exc:
        return {"enabled": False, "error": str(exc)}


@router.get("/dynamic/capability-graph/dump")
async def capability_graph_dump():
    """Phase 4: 运行时 Agent 能力图谱快照."""
    try:
        from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
        cg = get_capability_graph()
        if cg is None:
            return {"enabled": False, "instances": {}}
        return {"enabled": True, "instances": cg.dump()}
    except Exception as exc:
        return {"enabled": False, "error": str(exc)}


@router.get("/dynamic/switches")
async def dynamic_switches():
    """Phase 1-10: 动态编排增量开关一览."""
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    return {
        "phase1_llm_complexity": s.enable_llm_complexity,
        "phase2_instance_selector": s.enable_instance_selector,
        "phase2_llm_node_desc": s.enable_llm_node_desc,
        "phase2_llm_node_assign": s.enable_llm_node_assign,
        "phase3_llm_replan": s.enable_llm_replan,
        "phase4_runtime_registry": s.enable_runtime_registry,
        "phase5_plan_memory": s.enable_plan_memory,
        "phase5_pgvector": getattr(s, "pgvector_enabled", True),
        "enable_llm_conditional": getattr(s, "enable_llm_conditional", False),
        "enable_dynamic_node_manager": getattr(s, "enable_dynamic_node_manager", False),
        "replanner_expand_enabled": getattr(s, "replanner_expand_enabled", False),
        "enable_meta_cognition": getattr(s, "enable_meta_cognition", False),
        "enable_meta_cognition_llm": getattr(s, "enable_meta_cognition_llm", False),
        "enable_federated_plan_coordination": getattr(s, "enable_federated_plan_coordination", False),
    }

@router.get(
    "/dynamic/phase-switches",
    summary="Phase 5-17 深层演进开关状态一览",
    description="返回 Phase 5 (PlanMemory 质量感知) 到 Phase 17 (Delta 检查点) 所有新增强特性的开关运行时状态, 用于运维审计和灰度发布检查.",
)
async def phase_switches():
    """Phase 5-17: 深层演进开关状态一览."""
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    return {
        "phases": {
            "phase5_plan_memory_quality": getattr(s, "plan_memory_quality_weight_enabled", False),
            "phase5_plan_memory_adaptation": getattr(s, "plan_memory_adaptation_enabled", False),
            "phase7_llm_conditional": getattr(s, "enable_llm_conditional", False),
            "phase8_dynamic_node_manager": getattr(s, "enable_dynamic_node_manager", False),
            "phase8_replanner_expand": getattr(s, "replanner_expand_enabled", False),
            "phase9_meta_cognition": getattr(s, "enable_meta_cognition", False),
            "phase10_federation": getattr(s, "enable_federated_plan_coordination", False),
            "phase11_supervisor_loop": getattr(s, "enable_supervisor_loop", False),
            "phase11_supervisor_llm_decision": getattr(s, "supervisor_llm_decision_enabled", False),
            "phase12_batch_replanner": getattr(s, "enable_batch_replanner", False),
            "phase13_tiered_blackboard": getattr(s, "enable_tiered_blackboard", False),
            "phase14_federation_circuit_v2": getattr(s, "federation_circuit_v2_enabled", False),
            "phase15_dynamic_execution_mode": getattr(s, "enable_dynamic_execution_mode", False),
            "phase15_dynamic_mode_llm": getattr(s, "enable_dynamic_mode_llm", False),
            "phase16_causal_graph": getattr(s, "enable_causal_graph", False),
            "phase17_delta_checkpoint": getattr(s, "enable_delta_checkpoint", False),
        },
        "total_switches": 17,
        "phase_range": "5-17",
    }


@router.get("/settings/diagnose")
async def settings_diagnose():
    """运维审计: 返回所有 phase 开关当前值 vs 默认值."""
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    return s.diagnose_switches()


@router.get(
    "/federation/status",
    response_model=FederationStatusResponse,
    summary="Phase 10 Federation 网关 + per-engine 熔断器诊断",
    description="返回 FederationGateway 注册的远端引擎 endpoint、RemoteRegistry 节点列表、PerEngineCircuitBreaker 聚合诊断、累计调用数/失败数, 用于联邦调度运维监控.",
)
async def federation_status():
    """Phase 10: Federation 网关状态 + per-engine 熔断器诊断."""
    try:
        from agentportcore.engine.infrastructure.federation.gateway import get_federation_gateway
        gw = get_federation_gateway()
        if gw is None:
            return {"enabled": False, "error": "federation gateway not initialized"}

        cb_diag = {}
        try:
            from agentportcore.engine.domain.dynamic.services.federation_circuit import get_federation_circuit
            cb_diag = get_federation_circuit().diagnostics()
        except Exception:
            pass

        try:
            from agentportcore.engine.infrastructure.federation.remote_registry import get_registry
            registry = get_registry()
            registered_engines = list(registry.list_runtime_nodes()) if hasattr(registry, "list_runtime_nodes") else []
        except Exception:
            registered_engines = []

        return {
            "enabled": getattr(get_settings(), "enable_federated_plan_coordination", False),
            "endpoints": list(gw._endpoints.keys()) if hasattr(gw, "_endpoints") else [],
            "registered_engines": registered_engines,
            "circuit_breaker": cb_diag,
            "calls_total": getattr(gw, "_calls_total", 0),
            "calls_failed": getattr(gw, "_calls_failed", 0),
        }
    except Exception as exc:
        return {"enabled": False, "error": str(exc)}

@router.get('/api/v1/dag/runs/{run_id}/checkpoints')
async def list_run_checkpoints(run_id: str, current_user=Depends(get_current_user)):
    """Phase 8/9: 列出 Run 的所有 Checkpoint 快照."""
    await _enforce_run_access(run_id, current_user)
    try:
        from agentportcore.engine.infrastructure.postgres.dag_persistence import list_checkpoints
        snapshots = await list_checkpoints(run_id)
        return {"run_id": run_id, "snapshots": snapshots, "count": len(snapshots)}
    except Exception as exc:
        return {"run_id": run_id, "snapshots": [], "error": str(exc)}

@router.post('/api/v1/dag/runs/{run_id}/rollback')
async def rollback_run_to_snapshot(run_id: str, version: int | None = None, current_user=Depends(get_current_user)):
    """Phase 8/9: 将 Run 回滚到指定 Checkpoint 版本."""
    await _enforce_run_access(run_id, current_user)
    try:
        from agentportcore.engine.infrastructure.postgres.dag_persistence import rollback_to_snapshot
        return await rollback_to_snapshot(run_id, version=version)
    except Exception as exc:
        return {"success": False, "error": str(exc)}

@router.post('/api/v1/federation/plan-dispatch')
async def federation_plan_dispatch(request: Request):
    """Phase 10: Federation Plan 级 dispatch 执行入口."""
    try:
        body = await request.json()
        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import FederationPlanDispatcher
        dispatcher = FederationPlanDispatcher()
        from agentportcore.engine.domain.entities.dag import DagPlan
        plan_data = body.get("plan")
        if plan_data:
            plan = DagPlan.model_validate(plan_data)
        else:
            return {"success": False, "error": "missing plan in body"}
        result = await dispatcher.execute_distributed_plan(
            plan,
            source_engine_id=body.get("source_engine_id", "local"),
            engine_map=body.get("engine_map"),
        )
        return {"success": True, "result": result}
    except Exception as exc:
        return {"success": False, "error": str(exc)}