from __future__ import annotations

import json
import logging
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from langchain_core.runnables import RunnableConfig
from loguru import logger

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.orchestrator.unified_orchestrator import (
    OrchestratorState,
    analyze_node,
    direct_run_node,
    plan_node,
    plan_validator_node,
    validate_node,
    deep_dispatch_node,
    _execute_single_task,
)
from agentportcore.engine.planning.execution_service import ExecutionService

logger = logging.getLogger(__name__)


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


def _route_after_analyze(state: OrchestratorState) -> str:
    """Analyze 后路由: too_vague → END; L1 → direct_run; deep → deep_dispatch; else → plan."""
    clarity = state.get("clarity_level", "clear")
    if clarity == "too_vague":
        return END
    if state.get("needs_deep_search", False):
        return "deep_dispatch"
    level = state.get("complexity_level", "L2")
    if level == "L1":
        return "direct_run"
    return "plan"


def _route_after_validator(state: OrchestratorState) -> str:
    if not state.get("validation_passed", True):
        return END
    return "security_gate"


async def build_enhanced_orchestrator() -> Any:
    """构建增强编排器（复用 unified_orchestrator 的 analyze/plan/validate 合并节点）.

    流程:
      START → analyze → [plan|direct_run|deep_dispatch]
        → plan_validator → security_gate
        → execute → _execute_single_task → validate → [plan_validator|END]
    """
    sg = StateGraph(OrchestratorState)

    sg.add_node("analyze", analyze_node)
    sg.add_node("plan", plan_node)
    sg.add_node("direct_run", direct_run_node)
    sg.add_node("plan_validator", plan_validator_node)
    sg.add_node("security_gate", security_gate_node)
    sg.add_node("execute", execute_node)
    sg.add_node("_execute_single_task", _execute_single_task)
    sg.add_node("validate", validate_node)
    sg.add_node("deep_dispatch", deep_dispatch_node)

    sg.add_edge(START, "analyze")
    sg.add_conditional_edges("analyze", _route_after_analyze)
    sg.add_edge("deep_dispatch", END)
    sg.add_edge("direct_run", END)
    sg.add_edge("plan", "plan_validator")
    sg.add_conditional_edges("plan_validator", _route_after_validator)
    sg.add_edge("security_gate", "execute")
    sg.add_edge("_execute_single_task", "validate")
    sg.add_conditional_edges(
        "validate",
        lambda s: "plan_validator" if not s.get("validation_passed", True) else END,
    )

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
    "security_gate_node",
    "execute_node",
]