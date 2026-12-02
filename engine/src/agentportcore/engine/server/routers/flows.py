from __future__ import annotations

from typing import Any

from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.server.routers._shared import sse_stream
from agentportcore.engine.server.schemas import (
    CheckpointSaveRequest,
    CollaborationStartRequest,
    CollaborationStartResponse,
    CollaborationStateResponse,
    ExecutionTraceResponse,
    FlowCreateRequest,
    FlowCreateResponse,
    FlowDetailResponse,
    FlowListResponse,
    FlowRunRequest,
    FlowRunResponse,
    PlanModifierRequest,
    PlanModifierResponse,
    PlanOrderRequest,
    PlanState,
    PlanStateResponse,
    RollbackRequest,
    RollbackResponse,
    SharedContextResponse,
    SharedContextWriteRequest,
)
from agentportcore.engine.server.schemas.flow_schemas import (
    FlowEdgeSchema,
    FlowNodeSchema,
    PlanDetailResponse,
    PlanListItem,
    PlanListResponse,
    PlanStepDetail,
)
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse

router = APIRouter(tags=["flows"])

_flow_instances: dict[str, dict] = {}


def _build_flow_from_request(req: FlowCreateRequest, flow_id_override: str | None = None):
    from agentportcore.engine.domain.entities.flow import (
        FlowDefinition,
        FlowEdge,
        FlowNode,
        FlowNodeType,
    )

    nodes = []
    for n in req.nodes:
        meta = dict(n.metadata or {})
        if n.subflow_id and "subflow_id" not in meta:
            meta["subflow_id"] = n.subflow_id
        nodes.append(
            FlowNode(
                node_id=n.node_id,
                node_type=FlowNodeType(n.node_type),
                label=n.label,
                agent_slug=n.agent_slug,
                code_handler=n.code_handler,
                condition_expr=n.condition_expr,
                parallel_node_ids=n.parallel_node_ids,
                max_iterations=n.max_iterations,
                metadata=meta,
                scope=n.scope,
                is_guardian=n.is_guardian,
            )
        )
    edges = [
        FlowEdge(from_node=e.from_node, to_node=e.to_node, condition=e.condition, fallback=e.fallback)
        for e in req.edges
    ]
    return FlowDefinition(
        flow_id=flow_id_override or req.flow_id,
        name=req.name,
        description=req.description,
        start_node_id=req.start_node_id,
        end_node_id=req.end_node_id,
        version=req.version,
        nodes=nodes,
        edges=edges,
        metadata=req.metadata,
    )


@router.post("/flows", response_model=FlowCreateResponse)
async def create_flow(req: FlowCreateRequest) -> FlowCreateResponse:
    from agentportcore.engine.infrastructure.postgres.flow_repository import (
        flow_to_dict,
        get_flow_repository,
    )

    flow = _build_flow_from_request(req)
    validation_errors = flow.validate()

    repo = get_flow_repository()
    await repo.save(flow_to_dict(flow))

    try:
        from agentportcore.engine.application.services.flow_loader import flow_loader

        flow_loader.invalidate(flow.flow_id, flow.version)
    except Exception:
        pass

    metrics.incr("flow_registrations")
    return FlowCreateResponse(
        flow_id=req.flow_id,
        version=req.version,
        created=len(validation_errors) == 0,
        validation_errors=validation_errors,
    )


@router.get("/flows", response_model=FlowListResponse)
async def list_flows() -> FlowListResponse:
    from agentportcore.engine.infrastructure.postgres.flow_repository import (
        dict_to_flow,
        get_flow_repository,
    )

    repo = get_flow_repository()
    all_flows = await repo.list_all()
    flows = []
    seen_ids: set[str] = set()
    for data in all_flows:
        fid = data.get("flow_id", "")
        if fid in seen_ids:
            continue
        seen_ids.add(fid)
        status = data.get("status", "draft")
        try:
            flow = dict_to_flow(data)
            flows.append(
                {
                    "flow_id": fid,
                    "name": flow.name,
                    "version": flow.version,
                    "status": status,
                    "node_count": flow.node_count,
                    "edge_count": flow.edge_count,
                }
            )
        except Exception:
            flows.append(
                {
                    "flow_id": fid,
                    "name": data.get("name", ""),
                    "version": data.get("version", "1.0.0"),
                    "status": status,
                    "node_count": len(data.get("nodes", [])),
                    "edge_count": len(data.get("edges", [])),
                }
            )
    return FlowListResponse(flows=flows)


@router.get("/flows/{flow_id}", response_model=FlowDetailResponse)
async def get_flow(flow_id: str, version: str | None = None) -> FlowDetailResponse:
    from agentportcore.engine.infrastructure.postgres.flow_repository import (
        dict_to_flow,
        get_flow_repository,
    )

    repo = get_flow_repository()
    data = await repo.get(flow_id, version)
    if data is None:
        raise HTTPException(status_code=404, detail=f"flow {flow_id} not found")

    flow = dict_to_flow(data)
    return FlowDetailResponse(
        flow_id=flow.flow_id,
        name=flow.name,
        description=flow.description,
        version=flow.version,
        node_count=flow.node_count,
        edge_count=flow.edge_count,
        nodes=[
            FlowNodeSchema(
                node_id=n.node_id,
                node_type=n.node_type.value,
                label=n.label,
                agent_slug=n.agent_slug,
                code_handler=n.code_handler,
                condition_expr=n.condition_expr,
                parallel_node_ids=n.parallel_node_ids,
                max_iterations=n.max_iterations,
                scope=n.scope,
                is_guardian=n.is_guardian,
                subflow_id=n.metadata.get("subflow_id") if isinstance(n.metadata, dict) else None,
                metadata=n.metadata,
            )
            for n in flow.nodes
        ],
        edges=[
            FlowEdgeSchema(
                from_node=e.from_node,
                to_node=e.to_node,
                condition=e.condition,
                fallback=e.fallback,
            )
            for e in flow.edges
        ],
        metadata=flow.metadata,
    )


@router.put("/flows/{flow_id}", response_model=FlowCreateResponse)
async def update_flow(flow_id: str, req: FlowCreateRequest) -> FlowCreateResponse:
    from agentportcore.engine.infrastructure.postgres.flow_repository import (
        flow_to_dict,
        get_flow_repository,
    )

    flow = _build_flow_from_request(req, flow_id_override=flow_id)
    validation_errors = flow.validate()

    repo = get_flow_repository()
    await repo.save(flow_to_dict(flow))

    try:
        from agentportcore.engine.application.services.flow_loader import flow_loader

        flow_loader.invalidate(flow.flow_id, flow.version)
    except Exception:
        pass

    metrics.incr("flow_updates")
    return FlowCreateResponse(
        flow_id=flow_id,
        version=req.version,
        created=len(validation_errors) == 0,
        validation_errors=validation_errors,
    )


@router.delete("/flows/{flow_id}")
async def delete_flow(flow_id: str, version: str | None = None):
    from agentportcore.engine.infrastructure.postgres.flow_repository import get_flow_repository

    repo = get_flow_repository()
    removed = await repo.delete(flow_id, version)
    if not removed:
        raise HTTPException(status_code=404, detail=f"flow {flow_id} not found")

    try:
        from agentportcore.engine.application.services.flow_loader import flow_loader

        flow_loader.invalidate(flow_id, version)
    except Exception:
        pass

    return JSONResponse(content={"deleted": True})


@router.post("/flows/{flow_id}/publish")
async def publish_flow(flow_id: str, version: str | None = None):
    from agentportcore.engine.infrastructure.postgres.flow_repository import get_flow_repository

    repo = get_flow_repository()
    ok = await repo.publish(flow_id, version)
    if not ok:
        raise HTTPException(status_code=404, detail=f"flow {flow_id}@{version} not found")

    try:
        from agentportcore.engine.application.services.flow_loader import flow_loader

        flow_loader.invalidate(flow_id, version)
    except Exception:
        pass

    metrics.incr("flow_publishes")
    return JSONResponse(content={"flow_id": flow_id, "version": version, "published": True})


@router.post("/flows/{flow_id}/run", response_model=FlowRunResponse)
async def run_flow(flow_id: str, req: FlowRunRequest) -> FlowRunResponse:
    from agentportcore.engine.application.services.flow_loader import flow_loader
    from agentportcore.engine.application.use_cases.flow_run import FlowRunState, FlowRunUseCase

    try:
        flow = await flow_loader.load(flow_id, req.version)
    except Exception:
        raise HTTPException(status_code=404, detail=f"flow {flow_id} not found")

    validation_errors = flow.validate()
    if validation_errors:
        return FlowRunResponse(
            flow_id=flow_id,
            success=False,
            failed=True,
            error_message=f"flow validation failed: {validation_errors}",
        )

    from agentportcore.engine.application.use_cases.dag_exec import execute_dag_node

    _flow_uid = (req.initial_input or {}).get("user_id") or (req.initial_input or {}).get("uid") or "default"

    async def default_agent_executor(agent_slug: str, node_input: dict[str, Any]) -> dict[str, Any]:
        try:
            inputs = node_input.get("inputs") if isinstance(node_input.get("inputs"), dict) else node_input
            result = await execute_dag_node(
                agent_slug=agent_slug,
                node_id=node_input.get("node_id", "unknown"),
                task_description=str((req.initial_input or {}).get("query", "")),
                dag_thread_id=f"flow_{flow_id}",
                run_id=node_input.get("flow_id", flow_id),
                parent_output=inputs or {},
                input_vars={},
                context={"uid": _flow_uid, "user_query": (req.initial_input or {}).get("query", "")},
                execution_mode="sequential",
            )
            return result
        except Exception as exc:
            return {"agent_slug": agent_slug, "status": "failed", "error": str(exc)}

    use_case = FlowRunUseCase(flow=flow, agent_executor=default_agent_executor)
    metrics.incr("flow_runs")

    state: FlowRunState = await use_case.run_async(initial_input=req.initial_input)

    end_result = state.completed_nodes.get(flow.end_node_id)
    node_results: dict[str, dict[str, Any]] = {}
    for nid, res in state.completed_nodes.items():
        node_results[nid] = {
            "success": res.success,
            "output": res.output if isinstance(res.output, dict) else {"value": res.output},
            "error": res.error,
            "duration_ms": res.duration_ms,
        }
    return FlowRunResponse(
        flow_id=flow_id,
        run_id=state.run_id,
        success=not state.failed,
        failed=state.failed,
        error_message=state.error_message,
        step_count=state.step_count,
        completed_nodes=list(state.completed_nodes.keys()),
        final_output=end_result.output if end_result else {},
        node_results=node_results,
    )


# ═══════════════════════════════════════════════════════════
# v1.1.0 新增：MCP Toolbox 版本化端点
# ═══════════════════════════════════════════════════════════

from agentportcore.engine.domain.entities.toolbox import (
    ToolboxRegistry,
)

_toolbox_registry = ToolboxRegistry()


@router.post("/collaborations/start", response_model=CollaborationStartResponse)
async def start_collaboration(req: CollaborationStartRequest) -> CollaborationStartResponse:
    bundle = _port_bundle()
    config_kwargs = {}
    if req.config is not None:
        config_kwargs = {
            "max_collaborators": req.config.max_collaborators,
            "max_debate_rounds": req.config.max_debate_rounds,
            "consensus_threshold": req.config.consensus_threshold,
            "min_collaborators_for_consensus": req.config.min_collaborators_for_consensus,
        }
    collaborators = [{"agent_slug": c.agent_slug, "role": c.role, "weight": c.weight} for c in req.collaborators]
    result = bundle.collaboration.start_bounded_collaboration(collaborators, **config_kwargs)
    metrics.incr("collaboration_starts")
    return CollaborationStartResponse(**result)


@router.get("/collaborations/{collaboration_id}", response_model=CollaborationStateResponse)
async def get_collaboration_state(collaboration_id: str) -> CollaborationStateResponse:
    bundle = _port_bundle()
    try:
        result = bundle.collaboration.get_bounded_collaboration(collaboration_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"collaboration {collaboration_id} not found")
    return CollaborationStateResponse(**result)


@router.post("/collaborations/{collaboration_id}/transition")
async def transition_collaboration(collaboration_id: str, request: dict[str, str]):
    bundle = _port_bundle()
    target = request.get("state")
    if not target:
        raise HTTPException(status_code=400, detail="'state' field required")
    try:
        result = bundle.collaboration.transition_bounded_collaboration(collaboration_id, target)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"collaboration {collaboration_id} not found")
    if not result.get("ok", True):
        return JSONResponse(content=result, status_code=400)
    return JSONResponse(content=result)


# ═══════════════════════════════════════════════════════════
# v1.1.0 新增：Checkpoint 管理端点（统一走 deps.checkpoint_store）
# ═══════════════════════════════════════════════════════════


def _checkpoint_backend():
    from agentportcore.engine.application.deps import checkpoint_store

    return checkpoint_store


@router.get("/checkpoints/stats")
async def checkpoint_stats(thread_id: str | None = None):
    backend = _checkpoint_backend()
    if thread_id:
        try:
            info = await backend.info(thread_id=thread_id)
        except Exception:
            info = {"thread_id": thread_id, "checkpoint_count": 0, "latest": None, "use_pg": getattr(backend, "_use_pg", False)}
        return JSONResponse(content=info)
    try:
        from sqlalchemy import text

        from agentportcore.engine.infrastructure.postgres.database import db_manager

        total = 0
        threads = 0
        latest = None
        async with db_manager.session() as session:
            try:
                result = await session.execute(
                    text("SELECT COUNT(*) AS c, COUNT(DISTINCT thread_id) AS t FROM checkpoints")
                )
                row = result.fetchone()
                total = int(row[0]) if row is not None else 0
                threads = int(row[1]) if row is not None and row[1] is not None else 0
            except Exception:
                pass
            try:
                result = await session.execute(
                    text(
                        "SELECT thread_id, checkpoint_id, checkpoint_ns FROM checkpoints "
                        "ORDER BY (metadata->>'created_at') DESC LIMIT 1"
                    )
                )
                row = result.fetchone()
                if row is not None:
                    latest = {"thread_id": row[0], "checkpoint_id": row[1], "checkpoint_ns": row[2]}
            except Exception:
                pass
        return JSONResponse(
            content={
                "thread_id": None,
                "checkpoint_count": total,
                "distinct_threads": threads,
                "latest": latest,
                "use_pg": getattr(backend, "_use_pg", False),
            }
        )
    except Exception as exc:
        return JSONResponse(
            content={
                "thread_id": None,
                "checkpoint_count": 0,
                "distinct_threads": 0,
                "latest": None,
                "use_pg": getattr(backend, "_use_pg", False),
                "error": str(exc)[:300],
            }
        )


@router.get("/checkpoints/snapshot")
async def checkpoint_backend_snapshot():
    backend = _checkpoint_backend()
    return JSONResponse(content=backend.snapshot())


@router.post("/checkpoints/save")
async def checkpoint_save(req: CheckpointSaveRequest):
    backend = _checkpoint_backend()
    cid = await backend.save(
        thread_id=req.thread_id,
        checkpoint_id=req.checkpoint_id,
        state=req.state,
    )
    return JSONResponse(content={"checkpoint_id": cid, "thread_id": req.thread_id, "saved": True})


@router.get("/checkpoints/{thread_id}")
async def checkpoint_list(thread_id: str, limit: int = 50):
    backend = _checkpoint_backend()
    cps = await backend.list_checkpoints(thread_id=thread_id, limit=limit)
    return JSONResponse(content={"thread_id": thread_id, "checkpoints": cps})


@router.get("/checkpoints/{thread_id}/snapshot/{checkpoint_id}")
async def load_checkpoint(thread_id: str, checkpoint_id: str):
    backend = _checkpoint_backend()
    state = await backend.load(thread_id=thread_id, checkpoint_id=checkpoint_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"checkpoint {checkpoint_id} not found for thread {thread_id}")
    return JSONResponse(content={"thread_id": thread_id, "checkpoint_id": checkpoint_id, "state": state})


@router.post("/checkpoints/{thread_id}/{checkpoint_id}/restore")
async def restore_checkpoint(thread_id: str, checkpoint_id: str):
    backend = _checkpoint_backend()
    state = await backend.load(thread_id=thread_id, checkpoint_id=checkpoint_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"checkpoint {checkpoint_id} not found for thread {thread_id}")
    return JSONResponse(
        content={
            "restored": True,
            "thread_id": thread_id,
            "checkpoint_id": checkpoint_id,
            "state": state,
            "message": "checkpoint state loaded; use POST /runs with resume_from_checkpoint to continue execution",
        }
    )


@router.delete("/checkpoints/{thread_id}/{checkpoint_id}")
async def checkpoint_delete(thread_id: str, checkpoint_id: str, soft: bool = True):
    backend = _checkpoint_backend()
    if soft:
        marked = await backend.soft_delete_thread(thread_id)
        return JSONResponse(content={"deleted": True, "mode": "soft", "thread_id": thread_id, "checkpoint_id": checkpoint_id, "soft_marked": marked})
    else:
        await backend.delete_thread(thread_id)
        return JSONResponse(content={"deleted": True, "mode": "hard", "thread_id": thread_id, "checkpoint_id": checkpoint_id})


@router.post("/checkpoints/{thread_id}/restore")
async def checkpoint_restore(thread_id: str):
    backend = _checkpoint_backend()
    restored = await backend.restore_thread_from_trash(thread_id)
    return JSONResponse(content={"thread_id": thread_id, "restored": restored})


@router.post("/checkpoints/admin/purge")
async def checkpoint_admin_purge(grace_days: int = Query(default=7, ge=1)):
    backend = _checkpoint_backend()
    purged = await backend.purge_soft_deleted(grace_days=grace_days)
    return JSONResponse(content={"purged": purged, "grace_days": grace_days})


@router.post("/checkpoints/admin/evict")
async def checkpoint_admin_evict(ttl_days: int = Query(default=7, ge=1)):
    backend = _checkpoint_backend()
    result = await backend.evict_expired(ttl_seconds=ttl_days * 86400)
    return JSONResponse(content=result)


# ═══════════════════════════════════════════════════════════
# v1.1.0 新增：Agent Market 动态注册端点
# ═══════════════════════════════════════════════════════════

from agentportcore.engine.infrastructure.postgres.agent_market_repository import (
    AgentMarketRepository,
)

_agent_market = AgentMarketRepository()


# ═══════════════════════════════════════════════════════════
# v1.2.0 新增：动态域细粒度 Port API（P1 补齐 + P2 扩展）
# ═══════════════════════════════════════════════════════════


def _port_bundle():
    from agentportcore.engine.domain.dynamic import get_dynamic_bundle

    return get_dynamic_bundle()


@router.get("/plans/{plan_id}/state", response_model=PlanStateResponse)
async def get_plan_state(plan_id: str) -> PlanStateResponse:
    bundle = _port_bundle()
    state = bundle.planning.get_plan_state(plan_id)
    return PlanStateResponse(plan_id=plan_id, state=state)


@router.put("/plans/{plan_id}/state")
async def set_plan_state(plan_id: str, state: PlanState):
    bundle = _port_bundle()
    bundle.planning.set_plan_state(plan_id, state)
    return JSONResponse(content={"plan_id": plan_id, "state": state, "updated": True})


@router.post("/plans/{plan_id}/steps", response_model=PlanModifierResponse)
async def insert_plan_step(plan_id: str, req: PlanModifierRequest) -> PlanModifierResponse:
    bundle = _port_bundle()
    new_id = bundle.planning.insert_step(plan_id, req.step, after_step_id=req.after_step_id)
    return PlanModifierResponse(success=True, step_id=new_id)


@router.delete("/plans/{plan_id}/steps/{step_id}", response_model=PlanModifierResponse)
async def delete_plan_step(plan_id: str, step_id: str) -> PlanModifierResponse:
    bundle = _port_bundle()
    ok = bundle.planning.delete_step(plan_id, step_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"step {step_id} not found in plan {plan_id}")
    return PlanModifierResponse(success=True, step_id=step_id)


@router.put("/plans/{plan_id}/steps/reorder")
async def reorder_plan_steps(plan_id: str, req: PlanOrderRequest):
    bundle = _port_bundle()
    bundle.planning.reorder_steps(plan_id, req.new_order)
    return JSONResponse(content={"plan_id": plan_id, "new_order": req.new_order, "updated": True})


@router.put("/plans/{plan_id}/steps/{step_id}", response_model=PlanModifierResponse)
async def replace_plan_step(plan_id: str, step_id: str, req: PlanModifierRequest) -> PlanModifierResponse:
    bundle = _port_bundle()
    ok = bundle.planning.replace_step(plan_id, step_id, req.step)
    if not ok:
        raise HTTPException(status_code=404, detail=f"step {step_id} not found in plan {plan_id}")
    return PlanModifierResponse(success=True, step_id=step_id)


@router.get("/shared-context/{run_id}", response_model=SharedContextResponse)
async def read_shared_context(run_id: str, key: str | None = None) -> SharedContextResponse:
    bundle = _port_bundle()
    value = bundle.collaboration.get_shared_context(run_id=run_id, key=key)
    all_entries = bundle.collaboration.get_shared_context(run_id=run_id) if key is None else {}
    return SharedContextResponse(run_id=run_id, key=key, value=value, all_entries=all_entries if key is None else {})


@router.post("/shared-context/{run_id}")
async def write_shared_context(run_id: str, req: SharedContextWriteRequest):
    bundle = _port_bundle()
    ok = bundle.collaboration.write_shared_context(
        run_id=run_id,
        key=req.key,
        value=req.value,
        writer=req.writer,
        expected_version=req.expected_version,
    )
    return JSONResponse(content={"run_id": run_id, "key": req.key, "written": ok})


@router.get("/execution-trace/{session_id}", response_model=ExecutionTraceResponse)
async def get_execution_trace(session_id: str) -> ExecutionTraceResponse:
    bundle = _port_bundle()
    trace = bundle.intervention.get_execution_trace(session_id)
    return ExecutionTraceResponse(session_id=session_id, trace=trace)


@router.post("/rollback")
async def rollback_plan(req: RollbackRequest) -> RollbackResponse:
    bundle = _port_bundle()
    ok = bundle.intervention.rollback(req.plan_id, req.checkpoint)
    return RollbackResponse(success=ok, plan_id=req.plan_id, checkpoint=req.checkpoint if ok else None)


@router.get("/plans", response_model=PlanListResponse)
async def list_plans(
    status: str | None = None,
    complexity: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> PlanListResponse:
    bundle = _port_bundle()
    rows, total = bundle.planning.list_plans(status=status, complexity=complexity, limit=limit, offset=offset)
    plans = [PlanListItem(**r) for r in rows]
    return PlanListResponse(plans=plans, total=total, limit=limit, offset=offset)


@router.get("/plans/{plan_id}", response_model=PlanDetailResponse)
async def get_plan_detail(plan_id: str) -> PlanDetailResponse:
    bundle = _port_bundle()
    detail = bundle.planning.get_plan_detail(plan_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"plan {plan_id} not found")
    steps_raw = detail.get("steps", [])
    steps = [PlanStepDetail(**s) for s in steps_raw]
    return PlanDetailResponse(
        plan_id=detail.get("plan_id", plan_id),
        tenant_id=detail.get("tenant_id", "default"),
        status=detail.get("status", "pending"),
        plan_type=detail.get("plan_type"),
        complexity_level=detail.get("complexity_level"),
        verify_step_id=detail.get("verify_step_id"),
        waves=detail.get("waves", []),
        metadata=detail.get("metadata", {}),
        steps=steps,
        created_at=str(detail.get("created_at")) if detail.get("created_at") else None,
        updated_at=str(detail.get("updated_at")) if detail.get("updated_at") else None,
    )


@router.get("/plans/{plan_id}/events")
async def stream_plan_events(
    plan_id: str,
    resume_from_seq: int | None = Query(
        default=None,
        description="断点恢复起始 seq 号，<=此值的事件会被过滤掉（重连场景使用）",
        ge=0,
    ),
) -> StreamingResponse:
    from agentportcore.engine.application.deps import event_bus

    queue = await event_bus.subscribe_queue(plan_id, resume_from_seq=resume_from_seq)

    async def generator():
        try:
            async for frame in sse_stream(queue, resume_from_seq=resume_from_seq):
                yield frame
        finally:
            await event_bus.unsubscribe(plan_id, queue)


@router.post("/checkpoints/admin/run-janitor", tags=["admin"])
async def checkpoint_admin_run_janitor(
    ttl_days: int = Query(default=7, ge=1, description="清理 N 天前的 checkpoint"),
    keep_per_thread: int = Query(default=50, ge=5, description="每个 thread 保留 N 个版本"),
):
    from agentportcore.engine.infrastructure.checkpoint.pg_backend import pg_checkpoint_backend

    result = await pg_checkpoint_backend.run_janitor(
        ttl_seconds=ttl_days * 86400,
        keep_per_thread=keep_per_thread,
    )
    return JSONResponse(content={
        "status": "ok",
        "evicted_expired": result.get("evicted_expired", 0),
        "remaining_checkpoints": result.get("remaining_after_evict", 0),
        "ttl_days": ttl_days,
        "keep_per_thread": keep_per_thread,
    })
