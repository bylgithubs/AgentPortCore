from __future__ import annotations

import asyncio
from typing import Any, TypedDict

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send
from loguru import logger

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.planning.agent_registry import AgentRegistry, create_agent_registry
from agentportcore.engine.planning.llm_gateway import llm_gateway
from agentportcore.engine.planning.models import TaskPlan
from agentportcore.engine.planning.prompts import (
    EVALUATOR_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    REFLECTION_PROMPT,
)


class PlanState(TypedDict, total=False):
    query: str
    conversation_history: list[AnyMessage]
    plan: dict[str, Any]
    task_results: dict[str, Any]
    iteration: int
    max_iterations: int
    evaluation_score: float
    evaluation_feedback: str
    final_answer: str


async def _get_agent_registry() -> AgentRegistry:
    return await create_agent_registry()


def _parse_score(text: str) -> float:
    import re

    match = re.search(r'"score"\s*:\s*([\d.]+)', text)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            pass
    match2 = re.search(r'(\d+\.?\d*)\s*(?:/\s*10|分)', text)
    if match2:
        try:
            return float(match2.group(1))
        except ValueError:
            pass
    try:
        nums = re.findall(r'\d+\.?\d*', text)
        for n in nums:
            f = float(n)
            if 0 <= f <= 10:
                return f
    except Exception:
        pass
    return 0.0


def _format_deps(deps: dict[str, Any]) -> str:
    if not deps:
        return "(无前置依赖结果)"
    lines = []
    for tid, result in deps.items():
        text = str(result)
        if len(text) > 500:
            text = text[:500] + "..."
        lines.append(f"  [{tid}]: {text}")
    return "\n".join(lines)


def _extract_text(result: Any) -> str:
    if isinstance(result, dict):
        if "final_answer" in result:
            return str(result["final_answer"])
        if "messages" in result:
            msgs = result["messages"]
            if msgs:
                last = msgs[-1]
                if hasattr(last, "content"):
                    return str(last.content)
        return str(result)
    if hasattr(result, "content"):
        return str(result.content)
    return str(result)


# ── LangGraph Nodes ──────────────────────────────────────────────────────


async def planner_node(state: PlanState) -> dict[str, Any]:
    """LLM with_structured_output → TaskPlan (Pydantic 自动拓扑校验)."""
    settings = get_settings()
    ar = await _get_agent_registry()
    agent_caps = await ar.format_for_prompt()
    prompt = PLANNER_SYSTEM_PROMPT.format(agent_capabilities=agent_caps)

    llm = llm_gateway.get_chat_model(temperature=0.1)
    structured_llm = llm.with_structured_output(TaskPlan)

    user_msg = state.get("query", "")
    history = state.get("conversation_history", [])
    messages: list[Any] = [SystemMessage(content=prompt)]
    messages.extend(history[-10:] if history else [])
    messages.append(HumanMessage(content=user_msg))

    plan_obj = await structured_llm.ainvoke(messages)

    all_slugs = await ar.get_all_slugs()
    for task in plan_obj.tasks:
        if task.agent_slug not in all_slugs:
            raise ValueError(
                f"Task {task.task_id} agent_slug='{task.agent_slug}' "
                f"not in registry. Valid: {all_slugs}"
            )

    max_iters = getattr(settings, "planner_max_iterations", 5)
    return {
        "plan": plan_obj.model_dump(),
        "task_results": {},
        "iteration": 0,
        "max_iterations": max_iters,
        "final_answer": "",
        "evaluation_score": 0.0,
        "evaluation_feedback": "",
    }


async def _execute_single_task_node(state: PlanState) -> dict[str, Any]:
    """Send 动态调用的单任务执行节点 — 复用 BaseAgent.get_graph()."""
    task = state["task"]
    dependency_results = state.get("dependency_results", {})
    query = state.get("query", "")

    ar = await _get_agent_registry()
    agent_graph = await ar.get_compiled_graph(task["agent_slug"])

    prompt_text = f"""## 原始问题
{query}

## 当前子任务
{task['description']}

## 前置依赖结果
{_format_deps(dependency_results)}

请完成此子任务, 输出具体的可执行结果."""

    result = await agent_graph.ainvoke(
        {"messages": [HumanMessage(content=prompt_text)]},
        config={"configurable": {"thread_id": f"task_{task['task_id']}_{state.get('query', '')[:8]}"}},
    )

    return {
        "task_results": {task["task_id"]: _extract_text(result)},
    }


async def evaluator_node(state: PlanState) -> dict[str, Any]:
    """LLM 评估最终结果质量."""
    plan = TaskPlan(**state["plan"])
    synthesis_result = state["task_results"].get(plan.synthesis_task_id, "")

    llm = llm_gateway.get_chat_model(temperature=0.0)

    eval_msg = f"""原始问题:
{state.get('query', '')}

子任务执行结果:
{_format_deps(state.get('task_results', {}))}

最终综合答案 (task {plan.synthesis_task_id}):
{synthesis_result}

当前迭代: {state.get('iteration', 0)} / {state.get('max_iterations', 5)}

请评分并给出反馈。"""

    response = await llm.ainvoke([
        SystemMessage(content=EVALUATOR_PROMPT),
        HumanMessage(content=eval_msg),
    ])

    score = _parse_score(response.content)
    logger.info(
        f"[evaluator] score={score} iteration={state.get('iteration', 0)}/{state.get('max_iterations', 5)}"
    )

    final_answer = synthesis_result if score >= 7.0 else ""
    return {
        "evaluation_score": score,
        "evaluation_feedback": response.content,
        "final_answer": final_answer,
    }


async def reflection_node(state: PlanState) -> dict[str, Any]:
    """分级反思 — S1/S2 增量修改 (score>=5), S3 全量重规划 (score<5)."""
    iteration = state.get("iteration", 0)
    max_iter = state.get("max_iterations", 5)
    score = state.get("evaluation_score", 0.0)

    if iteration >= max_iter:
        logger.warning(f"[reflect] max iterations reached ({max_iter}), forcing END")
        return {"final_answer": state.get("final_answer", "达到最大迭代次数, 返回最后可用结果")}

    llm = llm_gateway.get_chat_model(temperature=0.3)
    plan = TaskPlan(**state["plan"])

    if score >= 5.0:
        reflection_prompt = REFLECTION_PROMPT.format(
            plan_json=plan.model_dump_json(indent=2),
            execution_summary=_format_deps(state.get("task_results", {})),
            score=score,
            feedback=state.get("evaluation_feedback", ""),
        )
        structured_llm = llm.with_structured_output(TaskPlan)
        new_plan_obj = await structured_llm.ainvoke([
            SystemMessage(content=reflection_prompt),
            HumanMessage(
                content=f"请修改 Plan (score={score}/10, iteration={iteration+1}), "
                "保留已成功的 task_results, 修改失败/不充分的部分"
            ),
        ])
        logger.info(f"[reflect] S1/S2 incremental plan modified, score={score}")
        return {
            "plan": new_plan_obj.model_dump(),
            "iteration": iteration + 1,
        }

    ar = await _get_agent_registry()
    agent_caps = await ar.format_for_prompt()
    planner_prompt = PLANNER_SYSTEM_PROMPT.format(agent_capabilities=agent_caps)

    structured_llm = llm.with_structured_output(TaskPlan)
    new_plan_obj = await structured_llm.ainvoke([
        SystemMessage(content=planner_prompt),
        HumanMessage(
            content=f"""{state.get("query", "")}

[上一轮失败反思 — 全量重规划]
score: {score}/10
feedback:
{state.get("evaluation_feedback", "")}

iteration={iteration+1}/{max_iter}
请重新规划。"""
        ),
    ])
    logger.warning(f"[reflect] S3 full replan triggered, score={score}")
    return {
        "plan": new_plan_obj.model_dump(),
        "iteration": iteration + 1,
        "task_results": {},
    }


# ── Router Functions ─────────────────────────────────────────────────────


def execute_loop_router(state: PlanState) -> Any:
    """PlanAndExecute 核心路由器 — Send 并行分发 或 Command(goto='evaluate')."""
    plan = TaskPlan(**state["plan"])
    done = set(state.get("task_results", {}).keys())
    executable = plan.executable_tasks(done)

    if not executable:
        logger.debug(f"[execute_loop] all tasks completed, routing to evaluate")
        return Command(goto="evaluate")

    sends = []
    for task in executable:
        deps = {
            dep: state["task_results"][dep]
            for dep in task.depends_on
            if dep in state["task_results"]
        }
        sends.append(
            Send(
                "_execute_single_task",
                {
                    "task": task.model_dump(),
                    "dependency_results": deps,
                    "query": state.get("query", ""),
                    "conversation_history": state.get("conversation_history", []),
                },
            )
        )

    logger.debug(f"[execute_loop] dispatching {len(sends)} parallel sends: {[s['task']['task_id'] for s in executable]}")
    return Command(goto=sends)


def _should_end_or_reflect(state: PlanState) -> str:
    score = state.get("evaluation_score", 0)
    iteration = state.get("iteration", 0)
    max_iter = state.get("max_iterations", 5)

    if score >= 7.0:
        logger.info(f"[evaluator] score={score} >= 7.0 → END (iteration={iteration})")
        return "end"

    if iteration >= max_iter:
        logger.warning(f"[evaluator] iteration={iteration} >= max={max_iter} → END")
        return "end"

    logger.info(f"[evaluator] score={score} < 7.0 → reflect (iteration={iteration+1}/{max_iter})")
    return "reflect"


# ── Graph Builder ───────────────────────────────────────────────────────


def _try_create_postgres_checkpointer() -> Any | None:
    try:
        try:
            asyncio.get_running_loop()
            return None
        except RuntimeError:
            pass

        from langgraph.checkpoint.postgres.aio import AsyncConnectionPool, AsyncPostgresSaver

        s = get_settings()
        url = s.database_url
        url = url.replace("postgresql+asyncpg://", "postgresql://")
        url = url.replace("postgresql+psycopg://", "postgresql://")

        async def _init() -> AsyncPostgresSaver:
            pool = AsyncConnectionPool(conninfo=url, min_size=1, max_size=4)
            await asyncio.wait_for(pool.open(), timeout=3.0)
            async with pool.connection() as conn:
                await conn.execute(
                    "CREATE TABLE IF NOT EXISTS checkpoint_blobs ("
                    "thread_id TEXT, checkpoint TEXT, blob BYTEA, "
                    "PRIMARY KEY (thread_id, checkpoint))"
                )
            return AsyncPostgresSaver(conn=pool)

        saver = asyncio.run(_init())
        return saver
    except Exception as exc:
        logger.debug(f"[checkpointer] AsyncPostgresSaver init failed: {exc}")
        return None


def build_plan_and_execute_graph() -> Any:
    """构建 LangGraph PlanAndExecute 官方范式图 — 方案 3 核心入口.

    节点数: 4 (planner, execute_loop, evaluate, reflect) + 1 Send target (_execute_single_task)
    显式边: START→planner, planner→execute_loop, evaluate→reflect, reflect→execute_loop
    条件边: execute_loop→[Send列表|evaluate], evaluate→[reflect|END]
    Pregel 并行: Send 列表自动并行 + barrier 同步
    """
    sg = StateGraph(PlanState)

    sg.add_node("planner", planner_node)
    sg.add_node("execute_loop", lambda s: None)
    sg.add_node("_execute_single_task", _execute_single_task_node)
    sg.add_node("evaluate", evaluator_node)
    sg.add_node("reflect", reflection_node)

    sg.add_edge(START, "planner")
    sg.add_edge("planner", "execute_loop")

    sg.add_conditional_edges(
        "execute_loop",
        execute_loop_router,
        {
            "_execute_single_task": "_execute_single_task",
            "evaluate": "evaluate",
        },
    )

    sg.add_edge("_execute_single_task", "execute_loop")

    sg.add_conditional_edges(
        "evaluate",
        _should_end_or_reflect,
        {
            "reflect": "reflect",
            "end": END,
        },
    )

    sg.add_edge("reflect", "execute_loop")

    pg_saver = _try_create_postgres_checkpointer()
    if pg_saver is not None:
        compiled = sg.compile(checkpointer=pg_saver)
        logger.info("[PlanAndExecute] compiled with AsyncPostgresSaver checkpointer")
    else:
        from langgraph.checkpoint.memory import MemorySaver

        compiled = sg.compile(checkpointer=MemorySaver())
        logger.info("[PlanAndExecute] compiled with MemorySaver (fallback)")

    _attach_observability(compiled)
    return compiled


def _attach_observability(compiled: Any) -> None:
    try:
        from langsmith.callback import LangSmithCallbackHandler

        settings = get_settings()
        if settings.langsmith_enabled:
            import os

            if os.environ.get("LANGSMITH_API_KEY"):
                handler = LangSmithCallbackHandler()
                callbacks = [handler]
                logger.info("[PlanAndExecute] LangSmith callback attached")
    except Exception as exc:
        logger.debug(f"[PlanAndExecute] observability attach skipped: {exc}")


async def run_plan_and_execute(
    query: str,
    *,
    thread_id: str,
    conversation_history: list[AnyMessage] | None = None,
    max_iterations: int | None = None,
) -> dict[str, Any]:
    """统一入口 — Run PlanAndExecute graph for a user query.

    Args:
        query: 用户问题
        thread_id: LangGraph thread_id (checkpoint 隔离)
        conversation_history: 可选对话历史
        max_iterations: 反思迭代上限 (None = settings.planner_max_iterations)

    Returns:
        {"final_answer": str, "plan": dict, "task_results": dict, "evaluation_score": float, "iteration": int}
    """
    graph = build_plan_and_execute_graph()
    settings = get_settings()
    max_iters = max_iterations or getattr(settings, "planner_max_iterations", 5)

    config = {"configurable": {"thread_id": thread_id}}

    initial_state: PlanState = {
        "query": query,
        "conversation_history": conversation_history or [],
        "plan": {},
        "task_results": {},
        "iteration": 0,
        "max_iterations": max_iters,
        "evaluation_score": 0.0,
        "evaluation_feedback": "",
        "final_answer": "",
    }

    final_state = await graph.ainvoke(initial_state, config=config)

    plan = final_state.get("plan", {})
    task_results = final_state.get("task_results", {})
    score = final_state.get("evaluation_score", 0.0)
    iteration = final_state.get("iteration", 0)
    final_answer = final_state.get("final_answer", "")

    logger.info(
        f"[PlanAndExecute] done: score={score} iteration={iteration} "
        f"tasks={len(plan.get('tasks', [])) if isinstance(plan, dict) else '?'} "
        f"thread={thread_id[:12]}"
    )

    return {
        "final_answer": final_answer,
        "plan": plan,
        "task_results": task_results,
        "evaluation_score": score,
        "iteration": iteration,
    }