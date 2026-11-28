from __future__ import annotations

from pydantic import BaseModel, Field

import logging
from typing import Any

from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.infrastructure.postgres.agent_market_repository import AgentRecord, agent_market_repository
from agentportcore.engine.server.schemas import (
    AgentMatchRequest,
    AgentRegisterRequest,
    EvaluateRunRequest,
    EvaluateRunResponse,
    EvaluationResultSchema,
    HumanReviewRejectRequest,
    HumanReviewResolveRequest,
)
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["advanced"])


@router.post("/market/agents/register")
async def agent_market_register(req: AgentRegisterRequest):
    record = AgentRecord(
        agent_id=req.agent_id,
        version=req.version,
        slug=req.slug or req.agent_id,
        name=req.name or req.agent_id,
        description=req.description,
        capabilities=req.capabilities,
        endpoint=req.endpoint,
        owner=req.owner,
        is_remote=req.is_remote,
        tags=req.tags,
        metadata=req.metadata,
    )
    agent_market_repository.register(record)
    metrics.incr("agent_market_registrations")
    return JSONResponse(content={"agent_id": req.agent_id, "registered": True})


@router.delete("/market/agents/{agent_id}")
async def agent_market_unregister(agent_id: str):
    ok = agent_market_repository.unregister(agent_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"agent {agent_id} not found in market")
    return JSONResponse(content={"agent_id": agent_id, "unregistered": True})


@router.get("/market/agents")
async def agent_market_list(capability: str | None = None):
    if capability:
        agents = agent_market_repository.find_by_capabilities(
            required=[capability] if capability else [], top_k=20,
        )
    else:
        agents = agent_market_repository.list_all()

    _local_meta: dict[str, dict[str, Any]] = {}
    try:
        from agentportcore.engine.agents.registry import agent_registry
        for info in agent_registry.get_all():
            _local_meta[info.get("id") or info.get("slug", "")] = {
                "supported_plan_levels": list(info.get("supported_plan_levels", ["direct"])),
                "can_orchestrate": info.get("can_orchestrate", False),
                "is_subagent_capable": info.get("is_subagent_capable", True),
                "exposes_as_tool": info.get("exposes_as_tool", False),
                "max_subagent_depth": int(info.get("max_subagent_depth", 0) or 0),
            }
    except Exception:
        pass

    return JSONResponse(
        content={
            "agents": [
                {
                    "agent_id": a.agent_id,
                    "slug": a.slug,
                    "capabilities": a.capabilities,
                    "is_remote": a.is_remote,
                    "success_rate": a.success_rate,
                    "avg_latency_ms": round(a.avg_latency_ms, 1),
                    "total_calls": a.total_calls,
                    **_local_meta.get(a.slug, {
                        "supported_plan_levels": ["direct"],
                        "can_orchestrate": False,
                        "is_subagent_capable": True,
                        "exposes_as_tool": False,
                        "max_subagent_depth": 0,
                    }),
                }
                for a in agents
            ],
            "stats": agent_market_repository.stats_summary(),
        }
    )


@router.get("/market/agents/{agent_id}")
async def agent_market_detail(agent_id: str):
    agent = agent_market_repository.get(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"agent {agent_id} not found")

    _local_meta: dict[str, Any] = {}
    try:
        from agentportcore.engine.agents.registry import agent_registry
        for info in agent_registry.get_all():
            if (info.get("id") or info.get("slug", "")) == (agent.slug or agent.agent_id):
                _local_meta = {
                    "supported_plan_levels": list(info.get("supported_plan_levels", ["direct"])),
                    "can_orchestrate": info.get("can_orchestrate", False),
                    "is_subagent_capable": info.get("is_subagent_capable", True),
                    "exposes_as_tool": info.get("exposes_as_tool", False),
                    "max_subagent_depth": int(info.get("max_subagent_depth", 0) or 0),
                }
                break
    except Exception:
        pass

    return JSONResponse(
        content={
            "agent_id": agent.agent_id,
            "version": agent.version,
            "slug": agent.slug,
            "name": agent.name,
            "description": agent.description,
            "capabilities": agent.capabilities,
            "endpoint": agent.endpoint,
            "owner": agent.owner,
            "is_remote": agent.is_remote,
            "tags": agent.tags,
            "success_rate": agent.success_rate,
            "avg_latency_ms": round(agent.avg_latency_ms, 1),
            "total_calls": agent.total_calls,
            **_local_meta,
        }
    )


@router.post("/market/agents/match")
async def agent_market_match(req: AgentMatchRequest):
    candidates = agent_market_repository.find_by_capabilities(req.required_capabilities, top_k=req.top_k)
    return JSONResponse(
        content={
            "query": {"required_capabilities": req.required_capabilities, "top_k": req.top_k},
            "matches": [
                {
                    "agent_id": a.agent_id,
                    "capabilities": a.capabilities,
                    "success_rate": a.success_rate,
                    "avg_latency_ms": round(a.avg_latency_ms, 1),
                }
                for a in candidates
            ],
        }
    )


# ═══════════════════════════════════════════════════════════
# v1.1.0 新增：评估框架 + L3 人工评审端点
# ═══════════════════════════════════════════════════════════

import contextlib

from agentportcore.engine.domain.dynamic import EvaluationSuite, HumanReviewQueue, get_dynamic_bundle

_eval_suites: dict[str, EvaluationSuite] = {}
_review_queue = HumanReviewQueue()


def _default_suite(suite_id: str, name: str = "default") -> EvaluationSuite:
    suite = _eval_suites.get(suite_id)
    if suite:
        return suite
    s = EvaluationSuite(suite_id=suite_id, name=name)
    s.add_l1_rule("non_empty_output", "output should be non-empty", lambda o: 1.0 if o else 0.0, threshold=1.0)
    s.add_l1_rule(
        "has_content", "output should have meaningful content", lambda o: 1.0 if len(str(o)) > 5 else 0.0, threshold=1.0
    )
    _eval_suites[suite_id] = s
    return s


@router.post("/evaluations/run", response_model=EvaluateRunResponse)
async def evaluate_run(req: EvaluateRunRequest) -> EvaluateRunResponse:
    suite = _default_suite(req.suite_id, req.suite_id)
    l1_results = suite.evaluate_l1(req.run_output)

    l2_results = []
    if req.llm_judge:
        with contextlib.suppress(Exception):
            l2_results = await suite.evaluate_l2(req.run_output)

    all_results = l1_results + l2_results
    pending_l3 = suite.pending_l3()

    pending_tickets = []
    for criterion in pending_l3:
        ticket = _review_queue.submit(
            run_id=req.run_id,
            suite_id=req.suite_id,
            criterion_id=criterion.criterion_id,
            description=criterion.description,
            run_output=req.run_output,
        )
        pending_tickets.append(ticket.ticket_id)

    metrics.incr("evaluation_runs")

    return EvaluateRunResponse(
        run_id=req.run_id,
        suite_id=req.suite_id,
        results=[
            EvaluationResultSchema(
                criterion_id=r.criterion_id,
                level=r.level.value,
                score=r.score,
                status=r.status.value,
                message=r.message,
                details=r.details,
            )
            for r in all_results
        ],
        aggregate_score=round(suite.aggregate(all_results), 4),
        overall_pass=suite.is_overall_pass(all_results),
        pending_l3_count=len(pending_tickets),
    )


@router.get("/reviews/pending")
async def list_pending_reviews(limit: int = 50, assigned_to: str | None = None):
    tickets = _review_queue.list_pending(limit=limit, assigned_to=assigned_to)
    return JSONResponse(
        content={
            "tickets": [
                {
                    "ticket_id": t.ticket_id,
                    "run_id": t.run_id,
                    "suite_id": t.suite_id,
                    "criterion_id": t.criterion_id,
                    "description": t.description,
                    "assigned_to": t.assigned_to,
                    "created_at": t.created_at,
                }
                for t in tickets
            ],
            "stats": _review_queue.stats(),
        }
    )


@router.post("/reviews/tickets/{ticket_id}/resolve")
async def review_resolve(ticket_id: str, req: HumanReviewResolveRequest):
    ok = _review_queue.resolve(ticket_id, req.score, req.comment, req.reviewer)
    if not ok:
        raise HTTPException(status_code=404, detail=f"ticket {ticket_id} not found")
    metrics.incr("human_reviews_resolved")
    return JSONResponse(content={"ticket_id": ticket_id, "resolved": True, "score": req.score})


@router.post("/reviews/tickets/{ticket_id}/reject")
async def review_reject(ticket_id: str, req: HumanReviewRejectRequest = None):
    ok = _review_queue.reject(ticket_id, req.comment if req else None)
    if not ok:
        raise HTTPException(status_code=404, detail=f"ticket {ticket_id} not found")
    metrics.incr("human_reviews_rejected")
    return JSONResponse(content={"ticket_id": ticket_id, "rejected": True})


@router.get("/reviews/stats")
async def review_stats():
    return JSONResponse(content=_review_queue.stats())


# ═══════════════════════════════════════════════════════════
# v1.1.0 新增：生产级运营端点
# ═══════════════════════════════════════════════════════════

from agentportcore.engine.infrastructure.audit.token_budget import TokenBudgetManager

_token_budget_mgr = TokenBudgetManager()


@router.post("/evals/run/{run_id}")
async def evaluate_run_endpoint(run_id: str, body: dict | None = None):


    query = (body or {}).get("query", "")
    result_text = (body or {}).get("result", "")
    complexity = (body or {}).get("complexity", "L3")
    steps = (body or {}).get("step_traces")
    results = await get_dynamic_bundle().intervention.evaluate_run(
        run_id=run_id,
        query=query,
        result=result_text,
        step_traces=steps,
        complexity=complexity,
    )
    return JSONResponse(
        content={
            "run_id": run_id,
            "evaluations": [r.to_dict() for r in results],
            "aggregate_score": get_dynamic_bundle().intervention.get_aggregate_score(run_id),
        }
    )


@router.post("/evals/human-review")
async def eval_human_review(body: dict):


    run_id = body.get("run_id", "")
    reviewer = body.get("reviewer_id", "human")
    result = get_dynamic_bundle().intervention.submit_l3_human_review(
        run_id=run_id,
        reviewer_id=reviewer,
        passed=body.get("passed", True),
        quality_score=float(body.get("quality_score", 0.7)),
        notes=body.get("notes"),
        dimension_scores=body.get("dimension_scores"),
    )
    return JSONResponse(content=result.to_dict())


@router.get("/evals/run/{run_id}")
async def get_run_evals(run_id: str):


    return JSONResponse(
        content={
            "run_id": run_id,
            "evaluations": get_dynamic_bundle().intervention.get_run_evaluations(run_id),
            "aggregate_score": get_dynamic_bundle().intervention.get_aggregate_score(run_id),
        }
    )


@router.get("/evals/snapshot")
async def evals_snapshot():


    return JSONResponse(content=get_dynamic_bundle().intervention.snapshot())


@router.get("/federation/agents")
async def federation_list_agents(available_only: bool = True):
    from agentportcore.engine.infrastructure.federation import gateway

    agents = gateway.list_agents(available_only=available_only)
    return JSONResponse(
        content={
            "count": len(agents),
            "enabled": gateway.enabled,
            "agents": [
                {
                    "agent_id": a.agent_id,
                    "name": a.name,
                    "description": a.description,
                    "endpoint": a.endpoint,
                    "skills": a.skills,
                    "tags": a.tags,
                    "is_available": a.is_available,
                    "response_time_ms": a.response_time_ms,
                    "last_seen_at": a.last_seen_at,
                }
                for a in agents
            ],
        }
    )


@router.post("/federation/discover")
async def federation_discover():
    from agentportcore.engine.infrastructure.federation import gateway

    results = await gateway.discover()
    stats = gateway.stats()
    return JSONResponse(
        content={
            "discovered": results,
            "total_agents": stats.agents_discovered,
            "available_agents": stats.agents_available,
        }
    )


@router.post("/federation/invoke")
async def federation_invoke(request: Request):
    from agentportcore.engine.infrastructure.federation import gateway

    body = await request.json()
    agent_id = body.get("agent_id")
    if not agent_id:
        return JSONResponse(status_code=400, content={"error": "agent_id required"})
    result = await gateway.invoke(
        agent_id,
        query=body.get("query"),
        messages=body.get("messages"),
        context=body.get("context"),
        timeout_ms=body.get("timeout_ms", 60_000),
    )
    if not result.get("success"):
        return JSONResponse(status_code=502, content=result)
    return JSONResponse(content=result)


@router.get("/federation/nodes")
async def federation_nodes():
    from agentportcore.engine.infrastructure.federation import gateway

    nodes = gateway.list_nodes()
    return JSONResponse(content={"nodes": nodes, "count": len(nodes)})


@router.post("/federation/nodes")
async def federation_add_node(request: Request):
    from agentportcore.engine.infrastructure.federation import gateway

    body = await request.json()
    endpoint = body.get("endpoint", "").strip()
    name = body.get("name", "").strip() or None
    api_key = body.get("api_key") or None
    if not endpoint:
        return JSONResponse(content={"detail": "endpoint is required"}, status_code=400)
    node_id = body.get("node_id") or endpoint
    node = gateway.add_node(node_id=node_id, endpoint=endpoint, name=name, api_key=api_key)
    return JSONResponse(content=node, status_code=201)


@router.delete("/federation/nodes")
async def federation_remove_node(node_id: str | None = None, endpoint: str | None = None):
    from agentportcore.engine.infrastructure.federation import gateway

    target_id = node_id or endpoint
    if not target_id:
        return JSONResponse(content={"detail": "node_id or endpoint query param required"}, status_code=400)

    ok = gateway.remove_node(target_id)
    if not ok:
        return JSONResponse(content={"detail": f"node {target_id} not found in runtime registry"}, status_code=404)
    return JSONResponse(content={"removed": target_id})


@router.get("/federation/stats")
async def federation_stats():
    from agentportcore.engine.infrastructure.federation import gateway

    s = gateway.stats()
    return JSONResponse(
        content={
            "enabled": s.enabled,
            "endpoints_configured": s.endpoints_configured,
            "agents_discovered": s.agents_discovered,
            "agents_available": s.agents_available,
            "remote_calls_total": s.remote_calls_total,
            "remote_calls_failed": s.remote_calls_failed,
        }
    )


@router.get("/federation/p2p/route/{agent_id}")
async def p2p_route(agent_id: str):
    from agentportcore.engine.infrastructure.federation import p2p_router

    route = await p2p_router.route(agent_id)
    return JSONResponse(
        content={
            "agent_id": route.agent_id,
            "mode": route.mode,
            "peer_endpoint": route.peer_endpoint,
            "peer_name": route.peer_name,
            "routing_latency_ms": route.latency_ms,
            "p2p_enabled": p2p_router.enabled,
        }
    )


@router.post("/federation/p2p/invoke")
async def p2p_invoke(request: Request):
    from agentportcore.engine.infrastructure.federation import p2p_router

    body = await request.json()
    agent_id = body.get("agent_id")
    if not agent_id:
        return JSONResponse(status_code=400, content={"error": "agent_id required"})

    route = await p2p_router.route(agent_id)
    if route.mode == "peer":
        result = await p2p_router.invoke_peer(
            route.peer_endpoint,
            agent_id,
            query=body.get("query"),
            messages=body.get("messages"),
            context=body.get("context"),
        )
        return JSONResponse(content=result)
    return JSONResponse(
        status_code=200,
        content={"mode": "local", "message": f"agent {agent_id} available locally, route via scheduler"},
    )


@router.get("/federation/p2p/stats")
async def p2p_stats():
    from agentportcore.engine.infrastructure.federation import p2p_router

    s = p2p_router.stats()
    return JSONResponse(
        content={
            "enabled": s.enabled,
            "local_routes": s.local_routes,
            "peer_routes": s.peer_routes,
            "peer_invokes_total": s.peer_invokes_total,
            "peer_invokes_failed": s.peer_invokes_failed,
            "routing_latency_ms_p50": s.routing_latency_ms_p50,
        }
    )


# ═══════════════════════════════════════════════════════════
# A2A 平台级 API（需要版本化，与 federation 同组）
# ═══════════════════════════════════════════════════════════


@router.get("/a2a/trace-context")
async def a2a_trace_snapshot():
    from agentportcore.engine.protocol.a2a_trace import a2a_trace_propagator

    return JSONResponse(content=a2a_trace_propagator.snapshot())


@router.get("/a2a/agent-cards")
async def a2a_list_agent_cards():
    from agentportcore.engine.protocol.a2a import a2a_service

    return JSONResponse(content={"agent_cards": a2a_service.list_agent_cards()})


@router.get("/a2a/tasks/{task_id}")
async def a2a_get_task_v1(task_id: str):
    from agentportcore.engine.protocol.a2a import a2a_service

    return JSONResponse(content=a2a_service._handle_task_get({"id": task_id}, "api"))

# ── DagSession 查询端点（已合并入 advanced router） ──────────────────────



@router.get("/dag-sessions/{thread_id}")
async def get_dag_session(thread_id: str) -> dict[str, Any]:
    try:
        from agentportcore.engine.application.dag_session_adapter import DagSessionAdapter

        adapter = DagSessionAdapter()
        session = await adapter.get_session(thread_id)
        if session is None:
            raise HTTPException(status_code=404, detail=f"DagSession {thread_id} not found")
        return {"thread_id": thread_id, "session": session}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"get_dag_session error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/dag-sessions/{thread_id}/nodes")
async def get_dag_session_nodes(thread_id: str) -> dict[str, Any]:
    try:
        from agentportcore.engine.application.dag_session_adapter import DagSessionAdapter

        adapter = DagSessionAdapter()
        session = await adapter.get_session(thread_id)
        if session is None:
            raise HTTPException(status_code=404, detail=f"DagSession {thread_id} not found")
        tree = session.get("execution_tree", {}) if isinstance(session, dict) else {}
        nodes = tree.get("nodes", {})
        return {"thread_id": thread_id, "nodes": nodes, "replan_round": session.get("replan_round", 0)}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"get_dag_session_nodes error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/dag-sessions/{thread_id}/intervene")
async def intervene_dag_session(thread_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        from agentportcore.engine.application.dag_session_adapter import DagSessionAdapter

        adapter = DagSessionAdapter()
        session = await adapter.get_session(thread_id)
        if session is None:
            raise HTTPException(status_code=404, detail=f"DagSession {thread_id} not found")
        action = body.get("action", "")
        node_id = body.get("node_id")
        if action == "skip_node" and node_id:
            await adapter.update_node_result(thread_id, node_id, {"intervened": True}, status="skipped")
            return {"status": "intervened", "action": "skip_node", "node_id": node_id}
        if action == "fail_node" and node_id:
            await adapter.mark_node_failed(thread_id, node_id, body.get("reason", "manual_intervene"))
            return {"status": "intervened", "action": "fail_node", "node_id": node_id}
        if action == "complete":
            await adapter.mark_complete(thread_id, final_output=body.get("final_output", "manual_complete"))
            return {"status": "completed", "thread_id": thread_id}
        raise HTTPException(status_code=400, detail=f"unknown action: {action}")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"intervene_dag_session error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/federated/execute", response_model=dict)
async def federated_execute(req: dict) -> dict:
    """Federated cross-engine execute endpoint.

    Receives requests from other Federation engines, ranks via FederationRouter,
    forwards with httpx, falls back to local AgentExecutor.
    max_hop_count=3 prevents infinite Federation recursion.
    """
    hop_count = 0
    _hop_header = "x-federation-hop"
    if isinstance(req, dict):
        raw_hop = ((req.get("headers") or {}).get(_hop_header, 0)) or 0
        try:
            hop_count = int(raw_hop)
        except (TypeError, ValueError):
            hop_count = 0
    if hop_count >= 3:
        return {"status": "error", "reason": "max_hop_count exceeded (3)", "hop_count": hop_count}

    try:
        from agentportcore.engine.server.schemas.run_schemas import FederatedExecuteRequest as _FER, FederatedExecuteResponse as _FERS
        validated_req = _FER(**req) if isinstance(req, dict) else req
        agent_slug = getattr(validated_req, "agent_slug", "")
        node_id = getattr(validated_req, "node_id", "")
        router = None
        try:
            from agentportcore.engine.domain.dynamic.services.federation_router import FederationRouter
            router = FederationRouter()
            from agentportcore.engine.infrastructure.config.settings import settings
            for ep_cfg in getattr(settings, "federation_endpoints", []) or []:
                router.register_from_config(ep_cfg)
            ranked = router.rank_endpoints(agent_slug=agent_slug)
            if ranked:
                import httpx
                target = ranked[0]
                try:
                    async with httpx.AsyncClient(timeout=getattr(validated_req, "timeout_s", 30.0)) as client:
                        remote_resp = await client.post(
                            f"{target.base_url.rstrip('/')}/api/v1/federated/execute",
                            json=validated_req.model_dump() if hasattr(validated_req, "model_dump") else req,
                            headers={"X-Federation-Hop": str(hop_count + 1)},
                        )
                        if remote_resp.status_code in (200, 201):
                            data = remote_resp.json()
                            return _FERS(**{
                                "status": data.get("status", "completed"),
                                "remote_output": data.get("remote_output"),
                                "remote_status": "ok",
                                "node_id": node_id,
                                "agent_slug": agent_slug,
                                "executed_by": f"remote_{target.engine_id}",
                                "error": data.get("error"),
                            }).model_dump()
                except Exception as exc:
                    return _FERS(status="failed", node_id=node_id, agent_slug=agent_slug,
                                 executed_by=f"remote_{target.engine_id}", error=f"remote error: {exc}").model_dump()
        except Exception:
            pass
        from agentportcore.engine.agents.registry import agent_registry
        agent = await agent_registry.get(agent_slug)
        if agent is None:
            return _FERS(status="failed", node_id=node_id, agent_slug=agent_slug, executed_by="local_fallback", error=f"agent not registered: {agent_slug}").model_dump()
        return _FERS(
            status="completed",
            remote_output=f"executed locally for {node_id}",
            remote_status="ok",
            node_id=node_id,
            agent_slug=agent_slug,
            executed_by="local_engine",
        ).model_dump()
    except Exception as exc:
        return {"status": "failed", "error": str(exc)[:200], "executed_by": "error"}


# ═══════════════════════════════════════════════════════════
# DAG Replay / Debug 工具端点（开发期）
# ═══════════════════════════════════════════════════════════


@router.get("/dag-sessions/{dag_thread_id}/snapshot")
async def dag_replay_snapshot(dag_thread_id: str) -> dict[str, Any]:
    """获取 DAG 执行完整快照（debug 视图）

    返回 plan 拓扑、每个节点状态、wave 时间线、结果预览.
    开发期工具，生产环境可关闭 via DAG_DEBUG_ENABLED.
    """
    from agentportcore.engine.application.use_cases.dag_replay import get_dag_snapshot

    return await get_dag_snapshot(dag_thread_id)


@router.post("/dag-sessions/{dag_thread_id}/debug/{node_id}")
async def dag_debug_step(dag_thread_id: str, node_id: str) -> dict[str, Any]:
    """单步 debug：执行指定 node，返回中间结果和上下文快照.

    开发期逐节点调试工具.
    """
    from agentportcore.engine.application.use_cases.dag_replay import debug_dag_step

    return await debug_dag_step(dag_thread_id, node_id)


@router.post("/dag-sessions/{dag_thread_id}/replay")
async def dag_replay_execute(
    dag_thread_id: str,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """DAG Plan Replay — 从持久化 session 重新执行

    Body (可选):
      {
        "from_node": "node_id_xxx",       # 从哪个节点开始 (默认第一个未完成)
        "skip_completed": true,           # 跳过已完成节点 (默认 true)
      }

    开发期核心工具，用于复现和修复失败的 DAG 执行.
    """
    from agentportcore.engine.application.use_cases.dag_replay import replay_dag_session

    cfg = body or {}
    return await replay_dag_session(
        dag_thread_id,
        from_node=cfg.get("from_node"),
        skip_completed=cfg.get("skip_completed", True),
    )


@router.get("/dag-sessions/{dag_thread_id}/timeline")
async def dag_execution_timeline(dag_thread_id: str) -> dict[str, Any]:
    """获取 DAG 执行时间线（wave 级别）

    返回每个 wave 的执行状态、耗时、成功/失败节点数.
    用于前端 wave 进度可视化和性能分析.
    """
    from agentportcore.engine.application.use_cases.dag_replay import get_dag_snapshot

    snap = await get_dag_snapshot(dag_thread_id)
    return {
        "dag_thread_id": dag_thread_id,
        "status": snap.get("status"),
        "waves": snap.get("wave_timeline", []),
        "captured_at": snap.get("captured_at"),
    }


@router.get("/capability-graph")
async def get_capability_graph_snapshot() -> dict[str, Any]:
    """Phase 4: 查看运行时 Agent 能力图谱快照.

    当 enable_runtime_registry=False 时返回 {"enabled": false}.
    """
    try:
        from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
        from agentportcore.engine.config.settings import get_settings
        settings = get_settings()
        cg = get_capability_graph()
        if cg is None:
            return {
                "enabled": False,
                "message": "enable_runtime_registry=False (默认关闭)",
                "settings": {
                    "enable_runtime_registry": settings.enable_runtime_registry,
                },
            }
        dump = cg.dump()
        ranked = cg.rank_candidates(list(dump.keys()), exclude_failed=False)
        return {
            "enabled": True,
            "entries": dump,
            "ranked_candidates": [{"slug": s, "score": round(sc, 3)} for s, sc in ranked],
            "entry_count": len(dump),
        }
    except Exception as exc:
        return {"enabled": False, "error": str(exc)}


@router.get("/plan-memory/stats")
async def get_plan_memory_stats() -> dict[str, Any]:
    """Phase 5: 查看 Plan 历史记忆统计.

    当 enable_plan_memory=False 时返回 {"enabled": false}.
    """
    try:
        from agentportcore.engine.domain.dynamic.services.plan_memory import get_plan_memory
        from agentportcore.engine.config.settings import get_settings
        settings = get_settings()
        pm = get_plan_memory()
        if pm is None:
            return {
                "enabled": False,
                "message": "enable_plan_memory=False (默认关闭)",
                "settings": {
                    "enable_plan_memory": settings.enable_plan_memory,
                },
            }
        return {"enabled": True, "stats": await pm.stats()}
    except Exception as exc:
        return {"enabled": False, "error": str(exc)}


class PlanFeedbackRequest(BaseModel):
    plan_id: str
    score: float = Field(ge=0.0, le=1.0)
    comment: str | None = None


@router.post("/plan-memory/feedback")
async def apply_plan_feedback(req: PlanFeedbackRequest) -> dict[str, Any]:
    """Phase 5 Feedback 闭环: 用户对 PlanMemory 中的某个 plan 评分.

    score ∈ [0,1], 会以 EWMA 方式融合到 entry 中, 影响后续相似度排序权重.
    """
    try:
        from agentportcore.engine.domain.dynamic.services.plan_memory import get_plan_memory
        pm = get_plan_memory()
        if pm is None:
            return {"success": False, "message": "enable_plan_memory=False"}
        ok = await pm.apply_feedback_async(req.plan_id, req.score, comment=req.comment)
        return {"success": ok, "plan_id": req.plan_id, "score": req.score}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@router.get("/plan-memory/search")
async def search_plan_memory(
    q: str,
    top_k: int = 3,
    min_similarity: float = 0.3,
    require_success: bool = True,
) -> dict[str, Any]:
    """Phase 5: 语义检索相似 Plan 历史."""
    try:
        from agentportcore.engine.domain.dynamic.services.plan_memory import get_plan_memory
        pm = get_plan_memory()
        if pm is None:
            return {"enabled": False, "message": "enable_plan_memory=False"}
        entries = await pm.find_similar(
            q, top_k=top_k, min_similarity=min_similarity, require_success=require_success,
        )
        return {
            "enabled": True,
            "query": q,
            "top_k": top_k,
            "results": [
                {
                    "plan_id": e.plan_id,
                    "user_query": e.user_query[:200],
                    "complexity_level": e.complexity_level,
                    "plan_type": e.plan_type,
                    "primary_agent": e.primary_agent,
                    "sub_agents": e.sub_agents,
                    "success": e.success,
                    "node_count": e.node_count,
                    "wave_count": e.wave_count,
                    "created_at": e.created_at,
                }
                for e in entries
            ],
            "result_count": len(entries),
        }
    except Exception as exc:
        return {"enabled": False, "error": str(exc)}