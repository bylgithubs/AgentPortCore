from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send
from langchain_core.runnables import RunnableConfig
from loguru import logger

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.orchestrator.unified_orchestrator import (
    OrchestratorState,
    complexity_eval_node,
    clarify_node,
    direct_run_node,
    planner_node,
    planner_simple_node,
    plan_validator_node,
    evaluate_node,
    reflect_node,
    deep_dispatch_node,
    _execute_single_task,
)
from agentportcore.engine.planning.execution_service import ExecutionService
from agentportcore.engine.planning.quality_gate import quality_gate_check
from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts
from agentportcore.engine.planning.preflight import preflight_dag_validate

logger = logging.getLogger(__name__)


_PLAN_MEMORY_REUSE_THRESHOLD = 0.8


async def plan_memory_node(state: OrchestratorState) -> dict[str, Any]:
    """PlanMemory 节点 — 检索历史相似计划 (阶段2).

    命中且相似度≥阈值 → 复用计划骨架，跳过Planner
    未命中或相似度不足 → 进入 Planner
    """
    from agentportcore.engine.planning.plan_memory_service import PlanMemoryService

    query = state.get("query", "")
    complexity = state.get("complexity_level", "L2")

    try:
        from agentportcore.engine.config_loader import PlanMemoryRetriever, PlanLearningMiddleware
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5

        cl = ConfigDomainLoaderV5()
        retriever = PlanMemoryRetriever(config_loader=cl)
        pm_service = PlanMemoryService(
            retriever=retriever,
            plan_learning=PlanLearningMiddleware(),
            min_similarity=0.55,
            top_k=3,
        )
        result = await pm_service.search(query=query, complexity=complexity)
    except Exception as exc:
        logger.warning(f"[plan_memory] search failed: {exc}")
        result = {"plan_memory": None, "recommended_skills": None, "recommended_agent_template": None}

    plan_memory = result.get("plan_memory")
    reused_plan: dict[str, Any] | None = None

    if plan_memory:
        top = plan_memory[0]
        top_sim = float(top.get("similarity", top.get("score", 0.0)) or 0.0)
        logger.info(
            f"[plan_memory] hit: {len(plan_memory)} plans, "
            f"top_similarity={top_sim:.3f}, avg_success_rate={result.get('success_rate_avg', 0)}"
        )
        if top_sim >= _PLAN_MEMORY_REUSE_THRESHOLD:
            candidate_plan = top.get("plan") or top.get("plan_structure") or top.get("task_plan")
            if isinstance(candidate_plan, dict) and candidate_plan.get("tasks"):
                reused_plan = candidate_plan
                logger.info(f"[plan_memory] reusing plan skeleton (similarity={top_sim:.3f})")

    update: dict[str, Any] = {
        "plan_feedback": {
            "plan_memory": plan_memory,
            "recommended_skills": result.get("recommended_skills"),
            "recommended_agent_template": result.get("recommended_agent_template"),
        },
    }
    if reused_plan is not None:
        update["plan"] = reused_plan
        update["execution_mode"] = "plan_memory_reuse"

    return update


async def security_gate_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """SecurityGate 节点 — 调用 SecurityGate 子图 (阶段1).

    高危任务 → interrupt 等待人工审批
    通过 → plan (PII脱敏后) 写回 state
    """
    from agentportcore.engine.orchestrator.security_gate import build_security_gate

    plan = state.get("plan", {})
    if not plan:
        return {}

    uid = ""
    project_id = None
    thread_id = None
    run_id = None
    if config and config.get("configurable"):
        c = config["configurable"]
        uid = c.get("uid", "")
        project_id = c.get("project_id")
        thread_id = c.get("thread_id")
        run_id = c.get("run_id")

    try:
        gate = build_security_gate()
        gate_result = await gate.ainvoke(
            {
                "plan": plan,
                "uid": uid,
                "project_id": project_id,
                "thread_id": thread_id,
                "run_id": run_id,
            },
            config=config,
        )
    except Exception as exc:
        logger.warning(f"[security_gate] subgraph invoke failed: {exc}, defaulting to pass")
        return {}

    if gate_result.get("blocked"):
        reason = gate_result.get("block_reason", "security_blocked")
        logger.warning(f"[security_gate] BLOCKED: {reason}")
        return {
            "validation_passed": False,
            "validation_summary": f"[SecurityGate] {reason}",
        }

    validated_plan = gate_result.get("plan", plan)
    return {"plan": validated_plan}


async def execute_node(state: OrchestratorState, config: RunnableConfig | None = None) -> Command:
    """Execute 节点 — ExecutionService Send 派发 + Store 断点续跑 (阶段1+3).

    流程:
      1. 从 TaskProgressStore 读取已完成任务 (断点续跑)
      2. 过滤掉已完成任务, 只派发未执行任务
      3. 使用 ExecutionService.build_sends 生成 Send 列表
    """
    from agentportcore.engine.planning.task_progress_store import TaskProgressStore

    plan = state.get("plan")
    if not plan:
        return Command(goto=END)

    plan_data = plan.model_dump() if hasattr(plan, "model_dump") else plan

    thread_id = ""
    if config and config.get("configurable", {}).get("thread_id"):
        thread_id = config["configurable"]["thread_id"]

    completed_tasks: list[str] = []
    if thread_id:
        try:
            store = TaskProgressStore()
            completed_tasks = await store.get_completed_tasks(thread_id)
        except Exception as exc:
            logger.debug(f"[execute] task_progress_store init failed: {exc}")

    if completed_tasks:
        logger.info(f"[execute] resume: skipping {len(completed_tasks)} completed tasks")

    sends = ExecutionService.build_sends(
        plan_data,
        node_name="_execute_single_task",
        skip_tasks=set(completed_tasks),
    )

    if not sends:
        logger.info("[execute] all tasks already completed, going to validate")
        return Command(goto="validate")

    logger.info(f"[execute] dispatching {len(sends)} parallel sends")
    return Command(goto=sends)


async def validate_node(state: OrchestratorState) -> Command:
    """Validate 节点 — 质量门禁 + 资源冲突 + 评估/反思 (阶段3).

    流程:
      1. detect_resource_conflicts → 有冲突则标记
      2. quality_gate_check → 不通过则触发重规划
      3. evaluate_node → 评分
      4. 根据评分决定 END / reflect / 局部重规划
    """
    plan = state.get("plan", {}) or {}

    conflicts = detect_resource_conflicts(plan)
    if conflicts:
        logger.warning(f"[validate] {len(conflicts)} resource conflicts detected")

    passed, reasons = quality_gate_check(state)
    if not passed:
        logger.warning(f"[validate] quality gate not passed: {reasons}")
        iteration = state.get("iteration", 0)
        max_iter = state.get("max_iterations", 5)
        if iteration >= max_iter:
            return Command(goto=END, update={"validation_passed": False, "resource_conflicts": conflicts})
        return Command(
            goto="reflect",
            update={
                "resource_conflicts": conflicts,
                "validation_passed": False,
                "validation_summary": "; ".join(reasons),
            },
        )

    eval_update = await evaluate_node(state)
    score = eval_update.get("evaluation_score", 0.0)

    if score >= 7.0:
        return Command(goto=END, update={**eval_update, "resource_conflicts": conflicts})

    iteration = state.get("iteration", 0)
    max_iter = state.get("max_iterations", 5)
    if iteration >= max_iter:
        return Command(goto=END, update={**eval_update, "resource_conflicts": conflicts})

    return Command(
        goto="reflect",
        update={**eval_update, "resource_conflicts": conflicts},
    )


def _route_after_analyze(state: OrchestratorState) -> str:
    """Analyze 后路由: too_vague → END; L1 → direct_run; deep → deep_dispatch; else → plan_memory."""
    clarity = state.get("clarity_level", "clear")
    if clarity == "too_vague":
        return END
    if state.get("needs_deep_search", False):
        return "deep_dispatch"
    level = state.get("complexity_level", "L2")
    if level == "L1":
        return "direct_run"
    return "plan_memory"


def _route_after_plan_memory(state: OrchestratorState) -> str:
    """PlanMemory 后路由: 已复用计划 → plan_validator; 否则进 Planner."""
    if state.get("execution_mode") == "plan_memory_reuse" and state.get("plan"):
        return "plan_validator"
    level = state.get("complexity_level", "L2")
    if level in ("L1", "L2"):
        return "planner_simple"
    return "planner"


def _route_after_validator(state: OrchestratorState) -> str:
    if not state.get("validation_passed", True):
        return END
    return "security_gate"


def _route_after_reflect(state: OrchestratorState) -> str:
    if not state.get("validation_passed", True):
        return END
    return "security_gate"


async def build_enhanced_orchestrator() -> Any:
    """构建 6 节点增强编排器.

    流程:
      START → complexity_eval → clarify → [plan_memory|direct_run|deep_dispatch]
        → planner/planner_simple → plan_validator → security_gate
        → execute → _execute_single_task → validate → [reflect|END]
    """
    sg = StateGraph(OrchestratorState)

    sg.add_node("complexity_eval", complexity_eval_node)
    sg.add_node("clarify", clarify_node)
    sg.add_node("plan_memory", plan_memory_node)
    sg.add_node("direct_run", direct_run_node)
    sg.add_node("planner", planner_node)
    sg.add_node("planner_simple", planner_simple_node)
    sg.add_node("plan_validator", plan_validator_node)
    sg.add_node("security_gate", security_gate_node)
    sg.add_node("execute", execute_node)
    sg.add_node("_execute_single_task", _execute_single_task)
    sg.add_node("validate", validate_node)
    sg.add_node("reflect", reflect_node)
    sg.add_node("deep_dispatch", deep_dispatch_node)

    sg.add_edge(START, "complexity_eval")
    sg.add_edge("complexity_eval", "clarify")
    sg.add_conditional_edges("clarify", _route_after_analyze)
    sg.add_edge("deep_dispatch", END)
    sg.add_edge("direct_run", END)

    sg.add_conditional_edges("plan_memory", _route_after_plan_memory)
    sg.add_edge("planner_simple", "plan_validator")
    sg.add_edge("planner", "plan_validator")
    sg.add_conditional_edges("plan_validator", _route_after_validator)
    sg.add_edge("security_gate", "execute")
    sg.add_edge("_execute_single_task", "validate")
    sg.add_conditional_edges("reflect", _route_after_reflect)

    settings = get_settings()
    checkpointer = None
    try:
        db_url = settings.database_url or ""
        if db_url.startswith("postgresql"):
            clean_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
            clean_url = clean_url.replace("postgresql+psycopg://", "postgresql://")
            from psycopg import AsyncConnection as _PsyAsyncConn
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
            _conn = await _PsyAsyncConn.connect(clean_url)
            checkpointer = AsyncPostgresSaver(_conn)
            await checkpointer.setup()
            logger.info("[EnhancedOrchestrator] AsyncPostgresSaver checkpointer enabled")
    except Exception as exc:
        logger.warning(f"[EnhancedOrchestrator] checkpointer init failed: {exc}")
        checkpointer = None

    graph = sg.compile(checkpointer=checkpointer)
    return graph


__all__ = [
    "build_enhanced_orchestrator",
    "plan_memory_node",
    "security_gate_node",
    "execute_node",
    "validate_node",
]