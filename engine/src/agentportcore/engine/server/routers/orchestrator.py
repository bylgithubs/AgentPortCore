from __future__ import annotations

import hashlib
from typing import Literal

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.entities.task_result import TaskStatus, task_result_to_text, task_status_of
from fastapi import APIRouter, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, Field

router = APIRouter(tags=["orchestrator"])


class OrchestratorRunRequest(BaseModel):
    query: str = Field(min_length=1, max_length=5000, description="用户原始问题")
    thread_id: str | None = Field(default=None, description="可选 — 线程ID, 不传自动生成")
    conversation_history: list[dict] | None = Field(default=None, description="可选 — 历史对话")


class OrchestratorRunResponse(BaseModel):
    trace_id: str | None = None
    thread_id: str
    final_answer: str
    execution_mode: Literal["direct_run", "simple_plan", "full_plan", "deep_nested", "unknown"]
    complexity_level: Literal["L1", "L2", "L3", "L4"]
    evaluation_score: float
    iteration: int
    plan: dict | None = None
    task_results: dict = Field(default_factory=dict)
    nested_results: list[dict] = Field(default_factory=list)
    total_tasks: int = 0
    success_count: int = 0
    agent_calls: list[str] = Field(default_factory=list)


class ComplexityAssessmentRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


class ComplexityAssessmentResponse(BaseModel):
    level: Literal["L1", "L2", "L3", "L4"]
    subtask_count: int
    needs_parallel: bool
    needs_reflection: bool
    needs_deep_search: bool
    target_agents: list[str]
    reasoning: str


def _hash_percent(text: str) -> int:
    h = hashlib.md5(text.encode()).hexdigest()
    return int(h[:8], 16) % 100


@router.get("/orchestrator/info")
async def orchestrator_info() -> dict:
    s = get_settings()
    from agentportcore.engine.infrastructure.checkpoint.shared_checkpointer import get_checkpointer_info
    from agentportcore.engine.infrastructure.cache.redis_cache import get_cache_info
    cp = get_checkpointer_info()
    ca = get_cache_info()
    return {
        "unified_orchestrator_mode": s.unified_orchestrator_mode,
        "unified_orchestrator_canary_percent": s.unified_orchestrator_canary_percent,
        "unified_orchestrator_complexity_llm_enabled": s.unified_orchestrator_complexity_llm_enabled,
        "deep_agent_max_depth": s.deep_agent_max_depth,
        "orchestrator_reflect_score_threshold": s.orchestrator_reflect_score_threshold,
        "checkpointer_pool_max_size": s.checkpointer_pool_max_size,
        "circuit_breaker_enabled": s.circuit_breaker_enabled,
        "checkpointer_connected": cp.get("connected", False),
        "checkpointer_type": cp.get("type", "none"),
        "redis_connected": ca.get("redis_connected", False),
        "cache_entries": ca.get("local_cache_entries", 0),
    }


@router.post("/orchestrator/assess", response_model=ComplexityAssessmentResponse)
async def orchestrator_assess(req: ComplexityAssessmentRequest) -> ComplexityAssessmentResponse:
    from agentportcore.engine.orchestrator.complexity_evaluator import ComplexityEvaluator
    evaluator = ComplexityEvaluator()
    assessment = await evaluator.evaluate(req.query)
    return ComplexityAssessmentResponse(**assessment.model_dump())


@router.post("/orchestrator/run", response_model=OrchestratorRunResponse)
async def orchestrator_run(req: OrchestratorRunRequest, request: Request) -> OrchestratorRunResponse:
    s = get_settings()

    if s.unified_orchestrator_mode == "off":
        raise HTTPException(
            status_code=503,
            detail="UnifiedOrchestrator is disabled (unified_orchestrator_mode=off). Use legacy endpoints.",
        )

    thread_id = req.thread_id or f"orch_{hashlib.md5(req.query.encode()).hexdigest()[:12]}"

    if s.unified_orchestrator_mode == "canary":
        percent = s.unified_orchestrator_canary_percent
        if _hash_percent(thread_id) >= percent:
            raise HTTPException(
                status_code=503,
                detail=f"Canary bypassed (thread_id hash >= {percent}). Legacy path active.",
            )

    if s.unified_orchestrator_mode == "shadow":
        pass

    from agentportcore.engine.orchestrator.canary import get_canary
    canary = get_canary()
    use_enhanced = canary.should_use_enhanced(
        thread_id=thread_id,
        mode=s.enhanced_orchestrator_mode,
        canary_percent=s.enhanced_orchestrator_canary_percent,
    )

    try:
        from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

        history = []
        if req.conversation_history:
            _msg_map = {
                "human": HumanMessage,
                "user": HumanMessage,
                "ai": AIMessage,
                "assistant": AIMessage,
                "system": SystemMessage,
            }
            for m in req.conversation_history:
                role = m.get("role", "user").lower()
                content = m.get("content", "")
                cls = _msg_map.get(role, HumanMessage)
                history.append(cls(content=content))

        if use_enhanced:
            from agentportcore.engine.orchestrator import build_enhanced_orchestrator
            enhanced_graph = await build_enhanced_orchestrator()
            _orch_uid = request.headers.get("x-user-uid", "default")
            result = await enhanced_graph.ainvoke(
                {"query": req.query, "messages": history, "uid": _orch_uid},
                config={"configurable": {"thread_id": thread_id, "uid": _orch_uid}},
            )
            canary.record_result(success=True)
        else:
            from agentportcore.engine.orchestrator.unified_orchestrator import run_unified_orchestrator
            result = await run_unified_orchestrator(
                query=req.query,
                thread_id=thread_id,
                messages=history,
                uid=request.headers.get("x-user-uid", "default"),
            )
    except Exception as exc:
        logger.error(f"[orchestrator_run] failed: {exc}")
        if use_enhanced:
            canary.record_result(success=False)
        raise HTTPException(status_code=500, detail=str(exc))

    plan = result.get("plan") or {}
    tasks = plan.get("tasks", [])
    task_results = result.get("task_results", {})

    agent_calls = list({(t.get("agent_slug") or "") for t in tasks}) if tasks else []
    success_count = sum(
        1 for v in task_results.values()
        if task_status_of(v) == TaskStatus.SUCCESS
    )

    trace_id = request.headers.get("x-trace-id") or f"orch-{thread_id}"

    try:
        from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

        run_result = {
            "conversation": [
                {"role": "user", "content": req.query},
                {"role": "assistant", "content": result.get("final_answer", "")},
            ],
            "agent_slug": "orchestrator",
            "run_output": result.get("final_answer", ""),
        }
        dag_run_result = None
        plan_data = result.get("plan") or {}
        if plan_data.get("tasks"):
            dag_run_result = {
                "user_query": req.query,
                "trigger": req.query,
                "steps": [
                    {
                        "node_id": t.get("task_id") or f"task_{i}",
                        "agent_slug": t.get("agent_slug", ""),
                        "description": t.get("description") or t.get("name", ""),
                        "result": task_result_to_text(task_results.get(t.get("task_id") or f"task_{i}", "")),
                    }
                    for i, t in enumerate(plan_data.get("tasks", []))
                ],
                "plan_graph": plan_data,
                "success": success_count >= len(tasks),
                "agent_slug": "orchestrator",
                "run_id": thread_id,
            }
        await cognitive_orchestrator.consolidate_after_run(
            run_id=thread_id,
            run_result=run_result,
            success=success_count >= len(tasks) if tasks else True,
            dag_run_result=dag_run_result,
            uid=request.headers.get("x-user-uid", "default"),
        )
    except Exception as _mem_exc:
        logger.debug(f"[orchestrator_run] memory consolidation failed: {_mem_exc}")

    serializable_task_results = {
        k: (v.to_dict() if hasattr(v, "to_dict") else v)
        for k, v in task_results.items()
    }

    return OrchestratorRunResponse(
        trace_id=trace_id,
        thread_id=thread_id,
        final_answer=result.get("final_answer", ""),
        execution_mode=result.get("execution_mode", "unknown"),
        complexity_level=result.get("complexity_level", "L1"),
        evaluation_score=result.get("evaluation_score", 0.0),
        iteration=result.get("iteration", 0),
        plan=plan if plan else None,
        task_results=serializable_task_results,
        nested_results=result.get("nested_results", []),
        total_tasks=len(tasks),
        success_count=success_count,
        agent_calls=[a for a in agent_calls if a],
    )

class OrchestratorStreamEvent(BaseModel):
    type: Literal["start", "complexity", "planner", "task_start", "task_done", "evaluate", "reflect", "deep", "end", "error"]
    data: dict = Field(default_factory=dict)
    trace_id: str | None = None


@router.post("/orchestrator/run/stream")
async def orchestrator_run_stream(req: OrchestratorRunRequest, request: Request):
    import hashlib
    from fastapi.responses import StreamingResponse

    thread_id = req.thread_id or f"orch_{hashlib.md5(req.query.encode()).hexdigest()[:12]}"

    async def _gen():
        try:
            from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
            from agentportcore.engine.orchestrator.unified_orchestrator import build_unified_orchestrator, _wrap_with_message_history, _get_session_history

            graph = await build_unified_orchestrator()
            runnable = _wrap_with_message_history(graph)
            history = []
            if req.conversation_history:
                _msg_map = {"human": HumanMessage, "user": HumanMessage, "ai": AIMessage, "assistant": AIMessage, "system": SystemMessage}
                for m in req.conversation_history:
                    role = m.get("role", "user").lower()
                    cls = _msg_map.get(role, HumanMessage)
                    history.append(cls(content=m.get("content", "")))

            if history:
                sess = _get_session_history(thread_id)
                sess.add_messages(history)

            initial = {
                "query": req.query,
                "messages": [],
                "iteration": 0,
                "max_iterations": getattr(req, "max_iterations", 5),
                "task_results": {},
                "plan": {},
                "evaluation_score": 0.0,
                "uid": request.headers.get("x-user-uid", "default"),
            }
            config = {"configurable": {"thread_id": thread_id, "session_id": thread_id, "uid": request.headers.get("x-user-uid", "default")}}

            yield f"event: start\ndata: {OrchestratorStreamEvent(type='start', data={'thread_id': thread_id}).model_dump_json()}\n\n"

            _TYPE_MAP = {
                "analyze": "complexity",
                "plan": "planner",
                "planner": "planner",
                "planner_simple": "planner",
                "plan_memory": "planner",
                "execute_waves": "task_start",
                "_execute_single_task": "task_done",
                "direct_run": "task_done",
                "validate": "evaluate",
                "deep_dispatch": "deep",
            }
            async for event in runnable.astream(initial, config=config, stream_mode="updates"):
                for node_name, node_output in event.items():
                    etype = _TYPE_MAP.get(node_name, "task_done")
                    if isinstance(node_output, dict):
                        stream_data = node_output
                    else:
                        stream_data = {"output": task_result_to_text(node_output)[:500]}
                    yield f"event: {etype}\ndata: {OrchestratorStreamEvent(type=etype, data=stream_data).model_dump_json()}\n\n"

            yield f"event: end\ndata: {OrchestratorStreamEvent(type='end', data={'thread_id': thread_id}).model_dump_json()}\n\n"
        except Exception as exc:
            yield f"event: error\ndata: {OrchestratorStreamEvent(type='error', data={'error': str(exc)[:500]}).model_dump_json()}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream")

@router.post("/supervisor/loop")
async def supervisor_loop_compat(req: OrchestratorRunRequest) -> OrchestratorRunResponse:
    from fastapi import HTTPException, Request as _Request
    try:
        return await orchestrator_run(req, _Request({"type": "http", "headers": []}))
    except HTTPException as e:
        if e.status_code == 503:
            return OrchestratorRunResponse(
                thread_id=req.thread_id or f"compat_{abs(hash(req.query)) % 100000}",
                final_answer="Supervisor compat endpoint — delegate to /orchestrator/run",
                execution_mode="unknown",
                complexity_level="L1",
            )
        raise


@router.post("/supervisor/loop/stream")
async def supervisor_loop_stream_compat(req: OrchestratorRunRequest):
    return await orchestrator_run_stream(req)


@router.get("/supervisor/loop/stream")
async def supervisor_loop_stream_compat_get(
    query: str | None = None,
    run_id: str | None = None,
    thread_id: str | None = None,
    max_iterations: int = 5,
):
    q = query or f"run_id={run_id or 'anonymous'}"
    tid = thread_id or run_id or f"compat_{abs(hash(q)) % 100000}"
    from agentportcore.engine.server.routers.orchestrator import OrchestratorRunRequest
    req = OrchestratorRunRequest(query=q, thread_id=tid)
    try:
        return await orchestrator_run_stream(req)
    except Exception as exc:
        from fastapi.responses import StreamingResponse
        err_json = '{"error": "' + str(exc)[:200].replace('"', "'") + '"}'
        return StreamingResponse(
            iter([f"event: error\ndata: {err_json}\n\n"]),
            media_type="text/event-stream",
        )


@router.get("/supervisor/loop")
async def supervisor_loop_compat_get(
    query: str,
    thread_id: str | None = None,
):
    from agentportcore.engine.server.routers.orchestrator import OrchestratorRunRequest
    req = OrchestratorRunRequest(query=query, thread_id=thread_id)
    from fastapi import Request as _Request
    _fake = _Request({"type": "http", "headers": []})
    return await orchestrator_run(req, _fake)