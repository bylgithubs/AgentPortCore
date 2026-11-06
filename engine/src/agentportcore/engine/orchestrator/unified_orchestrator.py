from __future__ import annotations

import asyncio
import hashlib
from contextlib import contextmanager as _cm
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langgraph.channels import DeltaChannel
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, Send
from langchain_core.runnables import RunnableConfig
from loguru import logger

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.orchestrator.clarify import QueryClarityDetector
from agentportcore.engine.planning.llm_gateway import llm_gateway
from agentportcore.engine.planning.models import TaskPlan
from agentportcore.engine.planning.prompts import (
    EVALUATOR_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    REFLECTION_PROMPT,
)
from agentportcore.engine.planning.validator import PlanValidator

try:
    from agentportcore.engine.infrastructure.cache.redis_cache import (
        circuit_breaker_check,
        circuit_breaker_record_failure,
        circuit_breaker_record_success,
    )
    _HAS_REDIS = True
except Exception:
    _HAS_REDIS = False


@_cm
def _tracer_span(name: str, **attrs):
    span = None
    try:
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer
        span = tracer.start_span(f"unified_orchestrator.{name}", attributes=attrs or None)
    except Exception:
        span = None
    try:
        yield span
    except Exception as exc:
        if span is not None:
            try:
                span.set_attribute("success", False)
                span.set_attribute("error", str(exc)[:500])
                from agentportcore.engine.infrastructure.observability.otel_tracer import tracer as _t
                _t.end_span_safe(span)
            except Exception:
                pass
        raise
    else:
        if span is not None:
            try:
                span.set_attribute("success", True)
                from agentportcore.engine.infrastructure.observability.otel_tracer import tracer as _t
                _t.end_span_safe(span)
            except Exception:
                pass


def _merge_dict(existing: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(existing) if existing else {}
    if new:
        merged.update(new)
    return merged


def _list_extend(existing: list[Any] | None, new: list[Any] | None) -> list[Any]:
    result = list(existing) if existing else []
    if new:
        result.extend(new)
    return result


class OrchestratorState(TypedDict, total=False):
    query: str
    conversation_history: Annotated[list[AnyMessage], DeltaChannel(reducer=add_messages, snapshot_frequency=1000)]
    complexity_level: Literal["L1", "L2", "L3", "L4"]
    subtask_count: int
    needs_parallel: bool
    needs_reflection: bool
    needs_deep_search: bool
    target_agents: list[str]
    complexity_reasoning: str
    execution_mode: str
    plan: dict[str, Any]
    task_results: Annotated[dict[str, Any], DeltaChannel(reducer=_merge_dict, snapshot_frequency=2000)]
    dependency_results: dict[str, Any]
    iteration: int
    max_iterations: int
    evaluation_score: float
    evaluation_feedback: str
    final_answer: str
    nested_results: Annotated[list[dict[str, Any]], DeltaChannel(reducer=_list_extend, snapshot_frequency=2000)]
    clarity_level: str
    clarity_score: float
    clarification_questions: list[str]
    clarification_applied: bool
    validation_passed: bool
    validation_summary: str
    plan_auto_fixed: bool
    plan_hashes: list[str]
    score_history: list[float]
    executed_tasks: Annotated[list[str], DeltaChannel(reducer=_list_extend, snapshot_frequency=2000)]
    plan_feedback: dict[str, Any]
    resource_conflicts: list[dict[str, Any]]


async def _get_agent_factory() -> Any:
    from agentportcore.engine.config_loader import AgentFactory
    return AgentFactory()


async def _get_agent_caps_for_prompt() -> str:
    try:
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5
        cl = ConfigDomainLoaderV5()
        all_cfg = await cl.load_all()
        agent_group = all_cfg.get("agent_template", {}) if isinstance(all_cfg, dict) else {}
        if not agent_group:
            agent_group = all_cfg.get("agents", {}) if isinstance(all_cfg, dict) else {}
        if isinstance(agent_group, dict) and agent_group:
            lines = []
            for slug, cfg in list(agent_group.items())[:8]:
                if isinstance(cfg, dict):
                    name = cfg.get("name", slug)
                    desc = cfg.get("description", "") or cfg.get("system_prompt", "")[:80]
                    caps = cfg.get("capabilities", []) or cfg.get("tools", [])
                    cap_str = ", ".join(str(c) for c in caps[:5]) if caps else ""
                    lines.append(f"  - {slug}: {name} (capabilities: {cap_str})")
                    if desc:
                        lines.append(f"    → {desc[:200]}")
                else:
                    lines.append(f"  - {slug}: {cfg}")
            if lines:
                return "\n".join(lines)
    except Exception as exc:
        logger.debug(f"[_get_agent_caps_for_prompt] ConfigDomainLoaderV5 unavailable: {exc}")
    return "  (agent capabilities unavailable — use target_agents from complexity_eval)"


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


def _merge_dicts(existing: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    merged.update(update)
    return merged


def _build_task_prompt(task: dict[str, Any], deps: dict[str, Any], query: str) -> str:
    task_desc = task.get("description", "") or task.get("name", "")
    agent_slug = task.get("agent_slug", "")
    deps_text = _format_deps(deps)
    return f"""原始问题: {query}

当前子任务 [{task.get("task_id", "")}] (agent={agent_slug}): {task_desc}

前置依赖结果:
{deps_text}

请专注完成上述子任务，输出清晰、可用于后续综合的结果。"""


async def complexity_eval_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    with _tracer_span("complexity_eval", query_preview=state.get("query", "")[:100]):
        from agentportcore.engine.orchestrator.complexity_evaluator import ComplexityEvaluator
        ev = ComplexityEvaluator()
        assessment = await ev.evaluate(state.get("query", ""))
        logger.info(f"[UnifiedOrchestrator] complexity={assessment.level}, subtasks={assessment.subtask_count}")
        return {
            "complexity_level": assessment.level,
            "subtask_count": assessment.subtask_count,
            "needs_parallel": assessment.needs_parallel,
            "needs_reflection": assessment.needs_reflection,
            "needs_deep_search": assessment.needs_deep_search,
            "target_agents": assessment.target_agents,
            "complexity_reasoning": assessment.reasoning,
        }


async def clarify_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    with _tracer_span("clarify_node", query_preview=state.get("query", "")[:80]):
        query = state.get("query", "")
        detector = QueryClarityDetector()
        assessment = await detector.detect_async(query)
        logger.info(f"[clarify] clarity={assessment.level}, score={assessment.score:.2f}, query_len={len(query)}")

        update: dict[str, Any] = {
            "clarity_level": assessment.level,
            "clarity_score": assessment.score,
            "clarification_applied": False,
        }

        if assessment.level == "too_vague":
            update["clarification_questions"] = assessment.suggested_questions or ["请详细描述你的需求"]
            logger.warning(f"[clarify] TOO_VAGUE → blocking with {len(update['clarification_questions'])} questions")
            update["final_answer"] = "⚠️ 需求描述不够清晰，建议补充以下信息后重试：\n" + "\n".join(
                f"  {i+1}. {q}" for i, q in enumerate(update["clarification_questions"])
            )
        elif assessment.level == "ambiguous" and assessment.clarified_query and assessment.clarified_query != query:
            update["query"] = assessment.clarified_query
            update["clarification_applied"] = True
            logger.info(f"[clarify] auto-applied clarified query: {assessment.clarified_query[:100]}")

        return update


async def _get_agent_factory() -> Any:
    from agentportcore.engine.config_loader import AgentFactory
    return AgentFactory()


async def _get_complexity_level_from_state(state: OrchestratorState) -> str:
    return str(state.get("complexity_level", "L1"))


async def direct_run_node(state: OrchestratorState, config: RunnableConfig | None = None) -> Command:
    with _tracer_span("direct_run"):
        complexity = str(state.get("complexity_level", "L1"))
        af = await _get_agent_factory()
        try:
            agent_graph = await af.create(
                complexity=complexity,
                user_input=state.get("query", ""),
            )
        except Exception as exc:
            logger.error(f"[direct_run] AgentFactory.create failed ({complexity}): {exc}")
            return Command(goto=END, update={"final_answer": f"[Agent unavailable: {exc}]"})

        messages = list(state.get("conversation_history", [])) + [HumanMessage(content=state.get("query", ""))]
        thread_id = state.get("thread_id", f"L1_{hash(state.get('query','')) % 100000}")
        try:
            result = await agent_graph.ainvoke(
                {"messages": messages},
                config={"configurable": {"thread_id": thread_id}},
            )
            final_text = _extract_text(result)
        except Exception as exc:
            final_text = f"[Error: {exc}]"

        return Command(
            goto=END,
            update={
                "final_answer": final_text,
                "execution_mode": "L1_direct_run_v20",
            },
        )


async def planner_node(state: OrchestratorState) -> dict[str, Any]:
    with _tracer_span("planner", complexity_level=state.get("complexity_level")):
        agent_caps = await _get_agent_caps_for_prompt()
        prompt = PLANNER_SYSTEM_PROMPT.format(agent_capabilities=agent_caps)

        from agentportcore.engine.planning.model_router import ModelRouter
        router = ModelRouter()
        route_cfg = await router.route(state.get("complexity_level", "L2"))
        llm = llm_gateway.get_chat_model(
            model=route_cfg.get("model"),
            temperature=route_cfg.get("temperature", 0.1),
        )

        fallbacks = route_cfg.get("fallbacks") or []
        if fallbacks:
            try:
                fallback_llms = [
                    llm_gateway.get_chat_model(model=fb, temperature=route_cfg.get("temperature", 0.1))
                    for fb in fallbacks
                ]
                llm = llm.with_fallbacks(fallback_llms)
            except Exception as exc:
                logger.debug(f"[planner] with_fallbacks setup failed: {exc}")

        structured_llm = llm.with_structured_output(TaskPlan)

        messages: list[Any] = [SystemMessage(content=prompt)]
        history = state.get("conversation_history", [])
        if history:
            messages.extend(history[-10:])
        messages.append(HumanMessage(content=state.get("query", "")))

        plan_obj = await structured_llm.ainvoke(messages)
        plan = plan_obj.model_dump()
        return {"plan": plan, "execution_mode": "L3_full_plan"}


async def planner_simple_node(state: OrchestratorState) -> dict[str, Any]:
    with _tracer_span("planner_simple"):
        target = state.get("target_agents", [])
        if target:
            agents = target[:3]
        else:
            try:
                agent_caps_str = await _get_agent_caps_for_prompt()
                agents = []
                for line in agent_caps_str.split("\n"):
                    if line.strip().startswith("- "):
                        slug = line.strip()[2:].split(":")[0].strip()
                        if slug and "(" not in slug:
                            agents.append(slug)
                agents = agents[:3] or ["primary"]
            except Exception:
                agents = ["primary"]

        tasks = []
        for idx, slug in enumerate(agents):
            tasks.append({
                "task_id": f"task_{idx}",
                "agent_slug": slug,
                "description": f"处理与 {slug} 相关的子任务",
                "depends_on": [f"task_{idx-1}"] if idx > 0 else [],
            })
        tasks.append({
            "task_id": "task_synthesis",
            "agent_slug": agents[-1],
            "description": "综合前序任务结果，给出最终答案",
            "depends_on": [t["task_id"] for t in tasks],
        })
        plan = {"tasks": tasks, "synthesis_task_id": "task_synthesis"}
        return {"plan": plan, "execution_mode": "L2_simple_plan"}


async def plan_validator_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    with _tracer_span("plan_validator", plan_preview=str(state.get("plan", {}))[:100]):
        plan_data = state.get("plan")
        query = state.get("query", "")
        validator = PlanValidator()

        try:
            result = await validator.validate(plan_data, query=query)
        except Exception as exc:
            logger.error(f"[plan_validator] unexpected error: {exc}, default to pass")
            return {"validation_passed": True, "validation_summary": f"validator_error: {exc}"}

        update: dict[str, Any] = {
            "validation_passed": result.is_valid,
            "validation_summary": result.summary if not result.is_valid else "",
            "plan_auto_fixed": result.auto_fixed,
        }

        if result.auto_fixed and result.replacement_plan is not None:
            update["plan"] = result.replacement_plan
            logger.warning(f"[plan_validator] auto-fixed plan: {result.summary}")

        if not result.is_valid:
            logger.error(
                f"[plan_validator] BLOCKED: reason={result.failure_reason}, "
                f"agent_missing={result.agent_check.missing}, "
                f"cycle={result.dep_conflict.cycle_detected}, "
                f"coverage={result.coverage.coverage_score:.2f}"
            )
            update["final_answer"] = (
                f"⚠️ 规划校验未通过，已自动阻断执行。\n"
                f"原因: {result.failure_reason}\n"
                f"详情: {result.summary}\n\n"
                f"建议: 请尝试重新描述需求，或调整Agent配置后重试。"
            )
        else:
            logger.info(
                f"[plan_validator] PASSED: tasks={len(plan_data.get('tasks', []))}, "
                f"auto_fixed={result.auto_fixed}"
            )

        return update


async def _execute_single_task(state: OrchestratorState) -> dict[str, Any]:
    with _tracer_span("_execute_single_task", task_id=state.get("task", {}).get("task_id"), agent=state.get("task", {}).get("agent_slug")):
        task = state["task"]
        dependency_results = state.get("dependency_results", {})
        query = state.get("query", "")
        agent_slug = task["agent_slug"]

        if _HAS_REDIS:
            allowed = await circuit_breaker_check(agent_slug)
            if not allowed:
                return {"task_results": {task["task_id"]: f"[SKIPPED] circuit breaker OPEN for {agent_slug}"}}

        complexity = str(state.get("complexity_level", "L2"))
        try:
            af = await _get_agent_factory()
            agent_graph = await af.create(
                complexity=complexity,
                user_input=task.get("description", query),
            )
        except Exception as exc:
            logger.error(f"[_execute_single_task] AgentFactory.create failed ({complexity}/{agent_slug}): {exc}")
            if _HAS_REDIS:
                await circuit_breaker_record_failure(agent_slug)
            return {"task_results": {task["task_id"]: f"[ERROR] agent unavailable: {exc}"}}

        prompt = _build_task_prompt(task, dependency_results, query)
        thread_id = f"task_{task['task_id']}_{query[:8]}"

        try:
            result = await agent_graph.ainvoke(
                {"messages": [HumanMessage(content=prompt)]},
                config={"configurable": {"thread_id": thread_id}},
            )
        except Exception as exc:
            logger.error(f"[_execute_single_task] agent invoke failed ({agent_slug}): {exc}")
            if _HAS_REDIS:
                await circuit_breaker_record_failure(agent_slug)
            return {"task_results": {task["task_id"]: f"[ERROR] {exc}"}}

        if _HAS_REDIS:
            await circuit_breaker_record_success(agent_slug)

        final_text = _extract_text(result)
        try:
            from agentportcore.engine.planning.task_progress_store import TaskProgressStore
            cfg = state.get("__runnable_config__") or {}
            thread_id = cfg.get("configurable", {}).get("thread_id", "") if isinstance(cfg, dict) else ""
            if thread_id:
                await TaskProgressStore().save_task_progress(
                    thread_id=thread_id,
                    task_id=task["task_id"],
                    result=final_text,
                )
        except Exception as _exc:
            logger.debug(f"[_execute_single_task] save progress failed: {_exc}")
        return {"task_results": {task["task_id"]: final_text}}


async def evaluate_node(state: OrchestratorState) -> dict[str, Any]:
    with _tracer_span("evaluate", iteration=state.get("iteration", 0)):
        task_results = state.get("task_results", {})
        if task_results:
            total = len(task_results)
            errors = sum(
                1 for v in task_results.values()
                if isinstance(v, str) and (v.startswith("[ERROR]") or v.startswith("[SKIPPED]"))
            )
            failure_rate = errors / total if total > 0 else 0.0
            if failure_rate > 0.5:
                logger.warning(
                    f"[evaluate] HIGH_FAILURE_RATE: {errors}/{total} tasks failed "
                    f"({failure_rate:.0%}), forcing replan"
                )
                return {
                    "evaluation_score": 3.0,
                    "evaluation_feedback": (
                        f"{errors}/{total} 任务执行失败，需重新规划。失败详情:\n"
                        + "\n".join(
                            f"  - {k}: {v[:120]}" for k, v in task_results.items()
                            if isinstance(v, str) and v.startswith("[ERROR]")
                        )
                    ),
                    "needs_reflection": True,
                }

        llm = llm_gateway.get_chat_model(temperature=0.0)
        plan_data = state.get("plan")
        if plan_data:
            plan = TaskPlan(**plan_data)
            synthesis = plan.get_task(plan.synthesis_task_id)
            synthesis_result = state["task_results"].get(plan.synthesis_task_id, "")
        else:
            synthesis_result = state.get("final_answer", "")

        eval_msg = f"""原始问题:
{state.get('query', '')}

子任务执行结果:
{_format_deps(state.get("task_results", {}))}

综合结果:
{synthesis_result}

当前迭代: {state.get('iteration', 0)} / {state.get('max_iterations', 5)}

请评分(0-10, 7分以上直接采纳, 5-6分建议增量修改, <5分建议全量重规划)并给出反馈。"""

        response = await llm.ainvoke([
            SystemMessage(content=EVALUATOR_PROMPT),
            HumanMessage(content=eval_msg),
        ])

        score = _parse_score(response.content)

        score_history = list(state.get("score_history", []))
        score_history.append(score)
        score_history = score_history[-10:]

        plan_hashes = list(state.get("plan_hashes", []))
        plan_data = state.get("plan")
        if plan_data:
            import hashlib
            plan_hash = hashlib.md5(
                json.dumps(plan_data, sort_keys=True, default=str).encode()
            ).hexdigest()[:12]
            plan_hashes.append(plan_hash)
            plan_hashes = plan_hashes[-10:]

        return {
            "evaluation_score": score,
            "evaluation_feedback": response.content,
            "score_history": score_history,
            "plan_hashes": plan_hashes,
        }


async def reflect_node(state: OrchestratorState) -> dict[str, Any]:
    with _tracer_span("reflect", iteration=state.get("iteration", 0), score=state.get("evaluation_score", 0)):
        from agentportcore.engine.planning.llm_gateway import llm_gateway
        from langchain_core.messages import SystemMessage, HumanMessage

        iteration = state.get("iteration", 0)
        max_iter = state.get("max_iterations", 5)
        score = state.get("evaluation_score", 0.0)

        score_history = state.get("score_history", [])
        plan_hashes = state.get("plan_hashes", [])

        if iteration >= 2 and score_history:
            recent = score_history[-3:]
            if len(recent) >= 2:
                improvement = recent[-1] - recent[0]
                if improvement < 1.0 and len(score_history) >= 3:
                    logger.warning(
                        f"[reflect] OSCILLATION_DETECTED: scores={score_history}, "
                        f"improvement={improvement:.2f} < 1.0 → auto-abort"
                    )
                    final_answer = state.get("final_answer", "")
                    if not final_answer:
                        plan_data = state.get("plan")
                        if plan_data:
                            synth_id = plan_data.get("synthesis_task_id", "")
                            final_answer = state.get("task_results", {}).get(synth_id, "")
                    if final_answer:
                        return {
                            "final_answer": f"⚠️ 重规划震荡超限，已终止迭代。\n"
                            f"最近分数: {score_history}，无实质改善。\n\n"
                            f"以下是当前最佳结果：\n\n{final_answer}",
                        }
                    return {
                        "final_answer": "⚠️ 重规划震荡超限，无法生成满意结果。请尝试简化需求或调整Agent配置后重试。",
                    }

        if iteration >= 3 and len(plan_hashes) >= 3:
            recent_hashes = plan_hashes[-4:]
            if len(recent_hashes) != len(set(recent_hashes)):
                logger.warning(
                    f"[reflect] REVERSE_OSCILLATION: plan returned to previous, hashes={plan_hashes[-4:]}"
                )
                return {
                    "final_answer": "⚠️ 重规划出现循环（反复回到同一方案），已终止。请尝试重新描述需求后重试。",
                }

        if iteration >= max_iter:
            logger.warning(f"[reflect] max iterations reached ({max_iter}), forcing END")
            return {
                "final_answer": state.get("final_answer") or state.get("task_results", {}).get(state.get("plan", {}).get("synthesis_task_id", ""), ""),
            }

        llm = llm_gateway.get_chat_model(temperature=0.3)
        plan = TaskPlan(**state["plan"])

        if score >= 5.0:
            reflection_prompt = REFLECTION_PROMPT.format(
                plan_json=plan.model_dump_json(indent=2),
                execution_summary=_format_deps(state.get("task_results", {})),
                score=score,
                feedback=state.get("evaluation_feedback", ""),
            )
            structured_llm = llm_gateway.structured(llm, TaskPlan)
            new_plan_obj = await structured_llm.ainvoke([
                SystemMessage(content=reflection_prompt),
                HumanMessage(
                    content=f"请修改Plan (score={score}/10, iteration={iteration+1}), "
                    "保留已成功的 task_results, 修改失败/不充分的部分"
                ),
            ])
            logger.info(f"[reflect] incremental plan modified, score={score}")
            return {
                "plan": new_plan_obj.model_dump(),
                "iteration": iteration + 1,
            }

        agent_caps = await _get_agent_caps_for_prompt()
        planner_prompt = PLANNER_SYSTEM_PROMPT.format(agent_capabilities=agent_caps)

        structured_llm = llm_gateway.structured(llm, TaskPlan)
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
        logger.warning(f"[reflect] full replan triggered, score={score}")
        return {
            "plan": new_plan_obj.model_dump(),
            "iteration": iteration + 1,
            "task_results": {},
        }


async def deep_dispatch_node(state: OrchestratorState, config: RunnableConfig | None = None) -> Command:
    with _tracer_span("deep_dispatch"):
        sub_query = state.get("query", "")
        logger.info(f"[deep_dispatch] spawning sub-orchestrator for: {sub_query[:80]}")
        try:
            sub_graph = build_unified_orchestrator()
            thread_id = f"deep_{state.get('thread_id', 'root')}_{hash(sub_query) % 100000}"
            sub_result = await sub_graph.ainvoke(
                {"query": sub_query, "conversation_history": []},
                config={"configurable": {"thread_id": thread_id}},
            )
            nested = state.get("nested_results", [])
            nested.append({
                "sub_query": sub_query,
                "final_answer": sub_result.get("final_answer", ""),
                "complexity_level": sub_result.get("complexity_level", "L1"),
                "execution_mode": sub_result.get("execution_mode", ""),
            })
            current_final = state.get("final_answer", "")
            sub_final = sub_result.get("final_answer", "")
            merged_final = f"{current_final}\n\n---\n\n{sub_final}" if current_final else sub_final
            return Command(goto=END, update={"final_answer": merged_final, "nested_results": nested})
        except Exception as exc:
            logger.error(f"[deep_dispatch] failed: {exc}")
            return Command(goto=END, update={"final_answer": f"[Deep search failed: {exc}]", "nested_results": state.get("nested_results", [])})


def _build_sends_from_plan(plan: dict[str, Any]) -> list[Send]:
    tasks = plan.get("tasks", [])
    if not tasks:
        return []
    sends = []
    for task in tasks:
        sends.append(Send(
            "_execute_single_task",
            {"task": task},
        ))
    return sends


async def execute_waves_node(state: OrchestratorState) -> Command:
    plan_data = state.get("plan")
    if not plan_data:
        return Command(goto=END)
    plan = TaskPlan(**plan_data) if isinstance(plan_data, dict) else plan_data
    sends = _build_sends_from_plan(plan.model_dump() if hasattr(plan, "model_dump") else plan)
    if not sends:
        return Command(goto=END)
    logger.info(f"[execute_waves] dispatching {len(sends)} parallel sends")
    return Command(goto=sends)


def build_plan_and_execute_graph() -> Any:
    return build_unified_orchestrator()


def run_plan_and_execute(*args, **kwargs) -> Any:
    return run_unified_orchestrator(*args, **kwargs)


async def build_unified_orchestrator() -> Any:
    sg = StateGraph(OrchestratorState)

    sg.add_node("complexity_eval", complexity_eval_node)
    sg.add_node("clarify", clarify_node)
    sg.add_node("direct_run", direct_run_node)
    sg.add_node("planner", planner_node)
    sg.add_node("planner_simple", planner_simple_node)
    sg.add_node("plan_validator", plan_validator_node)
    sg.add_node("execute_waves", execute_waves_node)
    sg.add_node("_execute_single_task", _execute_single_task)
    sg.add_node("evaluate", evaluate_node)
    sg.add_node("reflect", reflect_node)
    sg.add_node("deep_dispatch", deep_dispatch_node)

    sg.add_edge(START, "complexity_eval")
    sg.add_edge("complexity_eval", "clarify")

    def _route_after_clarify(state: OrchestratorState) -> str:
        clarity = state.get("clarity_level", "clear")
        if clarity == "too_vague":
            return END
        return _route_complexity(state)

    def _route_complexity(state: OrchestratorState) -> str:
        level = state.get("complexity_level", "L2")
        needs_deep = state.get("needs_deep_search", False)
        if needs_deep:
            return "deep_dispatch"
        if level == "L1":
            return "direct_run"
        if level == "L2":
            return "planner_simple"
        return "planner"

    sg.add_conditional_edges("clarify", _route_after_clarify)
    sg.add_edge("deep_dispatch", END)
    sg.add_edge("direct_run", END)

    sg.add_edge("planner_simple", "plan_validator")
    sg.add_edge("planner", "plan_validator")

    def _route_after_validator(state: OrchestratorState) -> str:
        passed = state.get("validation_passed", True)
        if not passed:
            return END
        return "execute_waves"

    sg.add_conditional_edges("plan_validator", _route_after_validator)

    sg.add_edge("_execute_single_task", "evaluate")

    def _route_after_evaluate(state: OrchestratorState) -> str:
        score = state.get("evaluation_score", 0.0)
        needs_reflect = state.get("needs_reflection", False)
        iteration = state.get("iteration", 0)
        max_iter = state.get("max_iterations", 5)
        if score >= 7.0 or not needs_reflect or iteration >= max_iter:
            final_answer = state.get("final_answer", "")
            if not final_answer:
                plan_data = state.get("plan")
                if plan_data:
                    synth_id = plan_data.get("synthesis_task_id", "")
                    final_answer = state.get("task_results", {}).get(synth_id, "")
            if final_answer:
                return "reflect" if score < 7.0 else END
            return END
        return "reflect"

    sg.add_conditional_edges("evaluate", _route_after_evaluate)
    sg.add_edge("reflect", "plan_validator")

    sg.add_edge("evaluate", END)

    settings = get_settings()
    checkpointer = None
    try:
        db_url = settings.database_url or ""
        if db_url.startswith("postgresql"):
            clean_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
            clean_url = clean_url.replace("postgresql+psycopg://", "postgresql://")
            from psycopg import AsyncConnection as _PsyAsyncConn
            _conn = await _PsyAsyncConn.connect(clean_url)
            checkpointer = AsyncPostgresSaver(_conn)
            await checkpointer.setup()
            logger.info("[UnifiedOrchestrator] AsyncPostgresSaver checkpointer enabled")
    except Exception as exc:
        logger.warning(f"[UnifiedOrchestrator] checkpointer init failed: {exc}, continuing without persistence")
        checkpointer = None

    graph = sg.compile(checkpointer=checkpointer)
    return graph


async def run_unified_orchestrator(
    query: str,
    thread_id: str | None = None,
    conversation_history: list[AnyMessage] | None = None,
    max_iterations: int | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    graph = await build_unified_orchestrator()

    max_iters = max_iterations or getattr(settings, "planner_max_iterations", 5)
    tid = thread_id or f"orch_{hashlib.md5(query.encode()).hexdigest()[:12]}"

    initial_state: OrchestratorState = {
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

    final_state = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": tid}})

    plan = final_state.get("plan", {})
    task_results = final_state.get("task_results", {})
    score = final_state.get("evaluation_score", 0.0)
    iteration = final_state.get("iteration", 0)
    final_answer = final_state.get("final_answer", "")
    complexity_level = final_state.get("complexity_level", "L1")
    execution_mode = final_state.get("execution_mode", "unknown")
    nested_results = final_state.get("nested_results", [])

    logger.info(
        f"[UnifiedOrchestrator] done: complexity={complexity_level} score={score} "
        f"iteration={iteration} mode={execution_mode} thread={tid[:12]}"
    )

    return {
        "final_answer": final_answer,
        "plan": plan,
        "task_results": task_results,
        "evaluation_score": score,
        "iteration": iteration,
        "complexity_level": complexity_level,
        "execution_mode": execution_mode,
        "nested_results": nested_results,
    }


OrchestratorRun = run_unified_orchestrator
BuildOrchestrator = build_unified_orchestrator