from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import contextmanager as _cm
from typing import Annotated, Any, Literal, TypedDict

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.orchestrator.clarify import QueryClarityDetector
from agentportcore.engine.orchestrator.collaboration_node import collaboration_consensus_node
from agentportcore.engine.orchestrator.plan_review_node import plan_review_node
from agentportcore.engine.orchestrator.security_gate import build_security_gate
from agentportcore.engine.planning.llm_gateway import llm_gateway
from agentportcore.engine.planning.models import TaskPlan
from agentportcore.engine.planning.preflight import preflight_dag_validate
from agentportcore.engine.planning.prompts import (
    EVALUATOR_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    REFLECTION_PROMPT,
)
from agentportcore.engine.planning.quality_gate import quality_gate_check
from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts
from agentportcore.engine.planning.validator import PlanValidator
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.channels import DeltaChannel
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import MessagesState, add_messages
from langgraph.types import Command, Send
from loguru import logger

try:
    from agentportcore.engine.infrastructure.cache.redis_cache import (
        circuit_breaker_check,
        circuit_breaker_record_failure,
        circuit_breaker_record_success,
        tenant_circuit_breaker_check,
        tenant_circuit_breaker_record_failure,
        tenant_circuit_breaker_record_success,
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


class OrchestratorState(MessagesState, total=False):
    query: str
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
    plan_memory_hit: bool
    plan_memory_score: float
    security_passed: bool
    blocked: bool
    block_reason: str
    uid: str
    project_id: int | None
    thread_id: str | None
    run_id: str | None


try:
    from pydantic import BaseModel, ConfigDict, Field

    class OrchestratorStateModel(BaseModel):
        """Pydantic 状态定义 — 与 TypedDict OrchestratorState 字段对齐, 用于类型校验与结构化输出.

        LangGraph 图内部仍使用 TypedDict (reducer 通道特性), 此 Model 用于:
          - 输入参数强校验
          - 状态快照序列化
          - 对外 API 的结构化响应
        """

        model_config = ConfigDict(arbitrary_types_allowed=True, extra="allow")

        query: str | None = None
        messages: list[Any] = Field(default_factory=list)
        complexity_level: Literal["L1", "L2", "L3", "L4"] | None = None
        subtask_count: int = 0
        needs_parallel: bool = False
        needs_reflection: bool = False
        needs_deep_search: bool = False
        target_agents: list[str] = Field(default_factory=list)
        complexity_reasoning: str | None = None
        execution_mode: str | None = None
        plan: dict[str, Any] = Field(default_factory=dict)
        task_results: dict[str, Any] = Field(default_factory=dict)
        dependency_results: dict[str, Any] = Field(default_factory=dict)
        iteration: int = 0
        max_iterations: int = 3
        evaluation_score: float = 0.0
        evaluation_feedback: str | None = None
        final_answer: str | None = None
        nested_results: list[dict[str, Any]] = Field(default_factory=list)
        clarity_level: str | None = None
        clarity_score: float = 0.0
        clarification_questions: list[str] = Field(default_factory=list)
        clarification_applied: bool = False
        validation_passed: bool = False
        validation_summary: str | None = None
        plan_auto_fixed: bool = False
        plan_hashes: list[str] = Field(default_factory=list)
        score_history: list[float] = Field(default_factory=list)
        executed_tasks: list[str] = Field(default_factory=list)
        plan_feedback: dict[str, Any] = Field(default_factory=dict)
        resource_conflicts: list[dict[str, Any]] = Field(default_factory=list)
        plan_memory_hit: bool = False
        plan_memory_score: float = 0.0
        plan_memory_id: int | None = None
        security_passed: bool = False
        blocked: bool = False
        block_reason: str | None = None
        uid: str | None = None
        project_id: int | None = None
        thread_id: str | None = None
        run_id: str | None = None

    def state_dict_to_model(state: dict[str, Any]) -> OrchestratorStateModel:
        """将 LangGraph TypedDict state 转为 Pydantic Model."""
        return OrchestratorStateModel(**{k: v for k, v in state.items() if k in OrchestratorStateModel.model_fields})

    def model_to_state_dict(model: OrchestratorStateModel) -> dict[str, Any]:
        """将 Pydantic Model 转为 LangGraph TypedDict state dict."""
        return model.model_dump(exclude_none=False)

    _HAS_PYDANTIC_STATE = True
except Exception:
    _HAS_PYDANTIC_STATE = False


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
    from agentportcore.engine.domain.entities.task_result import task_result_to_text

    lines = []
    for tid, result in deps.items():
        text = task_result_to_text(result)
        if len(text) > 500:
            text = text[:500] + "..."
        lines.append(f"  [{tid}]: {text}")
    return "\n".join(lines)


def _extract_text(result: Any) -> str:
    from agentportcore.engine.domain.entities.task_result import TaskResult, task_result_to_text

    if isinstance(result, TaskResult):
        return result.to_llm_text()
    if isinstance(result, dict):
        if "status" in result and isinstance(result.get("status"), str):
            return task_result_to_text(result)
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


async def analyze_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """Analyze 节点 — 合并 complexity_eval + clarify (方案 2.2 六节点收敛).

    一次节点内完成:
      1. 复杂度评估 (ComplexityEvaluator)
      2. 清晰度检测 + 自动澄清 (QueryClarityDetector)
      3. too_vague 直接返回澄清问题 → END (由路由处理)
    """
    tenant_id = str(state.get("tenant_id") or _get_tenant_from_config(config) or "default")
    if _HAS_REDIS:
        try:
            allowed = await tenant_circuit_breaker_check(tenant_id)
            if not allowed:
                return {
                    "final_answer": (
                        "⚠️ 租户级故障熔断已触发，请求暂时被拒绝。\n"
                        f"tenant_id={tenant_id} 已连续失败超阈值，请稍后重试或联系管理员。"
                    ),
                }
        except Exception as _exc:
            logger.debug(f"[Analyze] tenant_cb check skipped: {_exc}")

    update: dict[str, Any] = {}
    with _tracer_span("analyze", query_preview=state.get("query", "")[:100]):
        from agentportcore.engine.orchestrator.complexity_evaluator import ComplexityEvaluator
        ev = ComplexityEvaluator()
        assessment = await ev.evaluate(state.get("query", ""))
        logger.info(f"[Analyze] complexity={assessment.level}, subtasks={assessment.subtask_count}")
        update.update({
            "complexity_level": assessment.level,
            "subtask_count": assessment.subtask_count,
            "needs_parallel": assessment.needs_parallel,
            "needs_reflection": assessment.needs_reflection,
            "needs_deep_search": assessment.needs_deep_search,
            "target_agents": assessment.target_agents,
            "complexity_reasoning": assessment.reasoning,
        })

    query = state.get("query", "")
    detector = QueryClarityDetector()
    clarity = await detector.detect_async(query)
    logger.info(f"[Analyze] clarity={clarity.level}, score={clarity.score:.2f}")
    update.update({
        "clarity_level": clarity.level,
        "clarity_score": clarity.score,
        "clarification_applied": False,
    })

    if clarity.level == "too_vague":
        update["clarification_questions"] = clarity.suggested_questions or ["请详细描述你的需求"]
        update["final_answer"] = "⚠️ 需求描述不够清晰，建议补充以下信息后重试：\n" + "\n".join(
            f"  {i+1}. {q}" for i, q in enumerate(update["clarification_questions"])
        )
    elif clarity.level == "ambiguous" and clarity.clarified_query and clarity.clarified_query != query:
        update["query"] = clarity.clarified_query
        update["clarification_applied"] = True

    try:
        from agentportcore.engine.orchestrator.extension_registry import invoke_on_analyze
        ext_update = await invoke_on_analyze({**state, **update})
        if ext_update:
            update.update(ext_update)
    except Exception as _exc:
        logger.debug(f"[Analyze] extension invoke error: {_exc}")

    try:
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5
        cfg_loader = ConfigDomainLoaderV5()
        snapshot = await cfg_loader.load_config_snapshot(
            domain="orchestrator",
            complexity=str(update.get("complexity_level", state.get("complexity_level", "L2"))),
            tenant_id=tenant_id,
        )
        update["config_snapshot"] = snapshot
        token_cfg = snapshot.get("token", {})
        if isinstance(token_cfg, dict):
            budget = token_cfg.get("max_tokens") or token_cfg.get("budget_tokens")
            if budget is not None:
                update["token_budget"] = int(budget)
    except Exception as _exc:
        logger.debug(f"[Analyze] config snapshot skipped: {_exc}")

    return update


async def _get_complexity_level_from_state(state: OrchestratorState) -> str:
    return str(state.get("complexity_level", "L1"))


def _get_tenant_from_config(config: RunnableConfig | None) -> str | None:
    if not config:
        return None
    try:
        metadata = config.get("metadata") or {}
        tenant_id = metadata.get("tenant_id") or metadata.get("tenant")
        if tenant_id:
            return str(tenant_id)
        configurable = config.get("configurable") or {}
        tenant_id = configurable.get("tenant_id") or configurable.get("tenant")
        if tenant_id:
            return str(tenant_id)
    except Exception:
        pass
    return None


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
            return Command(goto=END, update={"final_answer": f"[error] agent unavailable: {exc}"})

        run_messages = [*state.get("messages", []), HumanMessage(content=state.get("query", ""))]
        thread_id = state.get("thread_id", f"L1_{hash(state.get('query','')) % 100000}")
        try:
            result = await agent_graph.ainvoke(
                {"messages": run_messages},
                config={"configurable": {"thread_id": thread_id}},
            )
            final_text = _extract_text(result)
        except Exception as exc:
            final_text = f"[error] {exc}"

        return Command(
            goto=END,
            update={
                "final_answer": final_text,
                "execution_mode": "L1_direct_run_v20",
            },
        )


async def _run_plan_validation(state: OrchestratorState, plan_data: dict[str, Any]) -> dict[str, Any]:
    """计划验证子流程 — 原 plan_validator_node 逻辑, 合并入 Planner 节点."""
    with _tracer_span("plan_validation", plan_preview=str(plan_data)[:100]):
        query = state.get("query", "")
        validator = PlanValidator()

        try:
            result = await validator.validate(plan_data, query=query)
        except Exception as exc:
            logger.error(f"[plan_validation] unexpected error: {exc}, default to pass")
            return {"validation_passed": True, "validation_summary": f"validator_error: {exc}"}

        update: dict[str, Any] = {
            "validation_passed": result.is_valid,
            "validation_summary": result.summary if not result.is_valid else "",
            "plan_auto_fixed": result.auto_fixed,
        }

        if result.auto_fixed and result.replacement_plan is not None:
            update["plan"] = result.replacement_plan
            logger.warning(f"[plan_validation] auto-fixed plan: {result.summary}")

        if not result.is_valid:
            logger.error(
                f"[plan_validation] BLOCKED: reason={result.failure_reason}, "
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
            return update

        plan_to_validate = update.get("plan") or plan_data or {}
        preflight_result = preflight_dag_validate(plan_to_validate)
        if not preflight_result.get("valid", False):
            reason = preflight_result.get("reason", "preflight_failed")
            logger.error(f"[plan_validation] preflight DAG validation failed: {reason}")
            update["validation_passed"] = False
            update["validation_summary"] = f"preflight_failed: {reason}"
            update["final_answer"] = (
                f"⚠️ 规划预检未通过，已阻断执行。\n"
                f"原因: {reason}\n"
                f"建议: 请检查任务依赖关系后重试。"
            )
            return update

        conflicts = detect_resource_conflicts(plan_to_validate)
        if conflicts:
            logger.warning(f"[plan_validation] detected {len(conflicts)} resource conflicts")
            update["resource_conflicts"] = conflicts
            conflict_summary = "; ".join(
                f"{c.get('task_a')}↔{c.get('task_b')}:{c.get('resource')}" for c in conflicts[:5]
            )
            update["validation_summary"] = (
                f"resource_conflicts({len(conflicts)}): {conflict_summary}"
            )

        try:
            from agentportcore.engine.planning.conflict_management import get_conflict_manager
            cm = get_conflict_manager()
            all_conflicts = cm.detect_all(plan_to_validate)
            non_resource = [c for c in all_conflicts if c.conflict_type != "resource_contention"]
            if non_resource:
                resolution_details = []
                for c in non_resource:
                    res = cm.resolve(c)
                    resolution_details.append(f"{c.conflict_type}:{res.strategy}")
                    if res.strategy == "replan":
                        update["validation_passed"] = False
                        update["validation_summary"] = (
                            f"conflict_requires_replan: {c.conflict_type} - {c.description}"
                        )
                        update["final_answer"] = (
                            f"⚠️ 检测到需重规划的冲突: {c.description}\n"
                            f"建议: 请重新描述需求以避免冲突后重试。"
                        )
                        return update
                    if res.strategy == "serialize":
                        _serialize_conflict_tasks(plan_to_validate, c)
                update["conflict_details"] = resolution_details
                logger.info(f"[plan_validation] conflict_manager: {len(non_resource)} conflicts resolved via {resolution_details}")
        except Exception as _exc:
            logger.debug(f"[plan_validation] conflict_manager skipped: {_exc}")

        try:
            from agentportcore.engine.planning.task_decomposition import (
                TaskDecomposer,
                DataFlowValidator,
            )
            decomposer = TaskDecomposer()
            dec_result = decomposer.validate(plan_to_validate)
            if not dec_result.valid:
                update["validation_summary"] = f"decomposition_invalid: {'; '.join(dec_result.violations[:3])}"
                logger.warning(f"[plan_validation] task decomposition issues: {dec_result.violations}")
            if dec_result.implicit_dependencies:
                for dep in dec_result.implicit_dependencies[:5]:
                    _add_implicit_dependency(plan_to_validate, dep)
                update["implicit_dependencies_added"] = len(dec_result.implicit_dependencies)
                logger.info(f"[plan_validation] added {len(dec_result.implicit_dependencies)} implicit dependencies")
            df_validator = DataFlowValidator()
            df_ok, df_issues = df_validator.validate(plan_to_validate)
            if not df_ok:
                logger.debug(f"[plan_validation] data flow issues: {df_issues}")
        except Exception as _exc:
            logger.debug(f"[plan_validation] task_decomposition skipped: {_exc}")

        try:
            from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
            cm = ConstraintModeler()
            constraint_ctx = {
                "deadline": state.get("deadline"),
                "tenant_id": state.get("tenant_id"),
                "uid": state.get("uid"),
                "budget": state.get("budget"),
            }
            constraint_result = await cm.validate(plan_to_validate, constraint_ctx)
            update["constraint_satisfaction_rate"] = constraint_result.satisfaction_rate
            if constraint_result.degraded_constraints:
                update["degraded_constraints"] = constraint_result.degraded_constraints
                logger.info(
                    f"[plan_validation] constraints degraded: {constraint_result.degraded_constraints}, "
                    f"satisfaction_rate={constraint_result.satisfaction_rate:.2f}"
                )
            if not constraint_result.all_satisfied:
                unsatisfied = [
                    r.constraint_type for r in constraint_result.results if not r.satisfied
                ]
                logger.warning(
                    f"[plan_validation] constraint check unsatisfied: {unsatisfied}, "
                    f"satisfaction_rate={constraint_result.satisfaction_rate:.2f}"
                )
        except Exception as _exc:
            logger.debug(f"[plan_validation] constraint_modeling skipped: {_exc}")

        try:
            from agentportcore.engine.planning.business_rule_watcher import get_business_rule_watcher
            watcher = get_business_rule_watcher()
            run_id = state.get("run_id", "")
            if run_id and watcher.is_run_affected(run_id):
                logger.warning(f"[plan_validation] run={run_id} affected by business rule change, forcing replan")
                update["validation_passed"] = False
                update["validation_summary"] = "business_rule_changed"
                update["final_answer"] = (
                    "⚠️ 检测到业务规则已变更，需重新规划。\n建议: 请重新提交需求以基于最新规则规划。"
                )
                watcher.clear_run(run_id)
                return update
        except Exception as _exc:
            logger.debug(f"[plan_validation] business_rule_watcher skipped: {_exc}")

        return update


async def plan_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """Plan 节点 — 合并 plan_memory 检索 + planner 生成 + plan_validator 验证 (方案 2.2 节点收敛).

    流程:
      1. 检索历史相似计划, 相似度≥0.85 则复用
      2. 未命中则用 RunnableBranch 按复杂度路由: L1/L2 → 模板计划; L3+ → LLM 结构化计划
      3. 调用 ExtensionPoint.on_plan 扩展钩子
      4. 运行 plan_validator 验证 (合并自原 plan_validator 节点)
    """
    with _tracer_span("plan", complexity_level=state.get("complexity_level")):
        try:
            from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

            wm = await cognitive_orchestrator.build_context(
                agent_slug="orchestrator",
                current_query=state.get("query", ""),
                conversation_thread_id=state.get("thread_id"),
                uid=state.get("uid"),
            )
            if wm.merged_context:
                state = {**state, "cognitive_memory_context": wm.merged_context}
        except Exception as _mem_exc:
            logger.debug(f"[plan] cognitive memory build failed: {_mem_exc}")

        update = await _try_plan_memory_reuse(state)
        if update.get("plan_memory_hit"):
            plan = update.get("plan") or {}
            try:
                from agentportcore.engine.orchestrator.extension_registry import invoke_on_plan
                ext_update = await invoke_on_plan(plan, {**state, **update})
                if ext_update:
                    update.update(ext_update)
            except Exception as _exc:
                logger.debug(f"[plan] extension on_plan error: {_exc}")
            validation = await _run_plan_validation({**state, **update}, plan)
            update.update(validation)
            return update

        from langchain_core.runnables import RunnableBranch, RunnableLambda

        simple_runnable = RunnableLambda(_build_simple_plan)
        llm_runnable = RunnableLambda(_build_llm_plan)
        branch = RunnableBranch(
            (lambda s: str(s.get("complexity_level", "L2")) in ("L1", "L2"), simple_runnable),
            llm_runnable,
        )
        update = await branch.ainvoke(state)

        plan = update.get("plan") or {}
        try:
            from agentportcore.engine.orchestrator.extension_registry import invoke_on_plan
            ext_update = await invoke_on_plan(plan, {**state, **update})
            if ext_update:
                update.update(ext_update)
        except Exception as _exc:
            logger.debug(f"[plan] extension on_plan error: {_exc}")

        validation = await _run_plan_validation({**state, **update}, plan)
        update.update(validation)
        await _persist_plan_memory(state, update)
        return update


async def _persist_plan_memory(state: OrchestratorState, update: dict[str, Any]) -> None:
    """将新生成的计划存入 plan_memory_v20, 供后续相似计划复用."""
    try:
        if update.get("plan_memory_hit"):
            return
        query = state.get("query", "")
        if not query or not query.strip():
            return
        plan_json = update.get("plan")
        if not plan_json:
            return
        from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
        retriever = PlanMemoryRetriever()
        try:
            from agentportcore.engine.application import deps
            _embeddings = deps.embeddings
        except Exception:
            _embeddings = None
        embedding = None
        if _embeddings is not None:
            try:
                result = await _embeddings.embed([query])
                embedding = result[0] if result else None
            except Exception:
                embedding = None
        if embedding is None:
            return
        complexity = state.get("complexity_level", "L2")
        plan_id = await retriever.store(
            user_input=query,
            embedding=embedding,
            complexity=complexity,
            plan_json=plan_json,
            tenant_id=state.get("uid") or "global",
        )
        if plan_id:
            update["plan_memory_id"] = plan_id
            logger.info(f"[plan] plan persisted to plan_memory id={plan_id}")
    except Exception as exc:
        logger.debug(f"[plan] persist plan_memory skipped: {exc}")


async def _try_plan_memory_reuse(state: OrchestratorState) -> dict[str, Any]:
    query = state.get("query", "")
    complexity = state.get("complexity_level", "L2")
    if not query:
        return {"plan_memory_hit": False}

    try:
        from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
        from agentportcore.engine.planning.plan_memory_service import PlanMemoryService

        retriever = PlanMemoryRetriever()
        try:
            from agentportcore.engine.application import deps
            _plan_learning = deps.plan_learning
            _embeddings = deps.embeddings
        except Exception:
            _plan_learning = None
            _embeddings = None
        _embedder = None
        if _embeddings is not None:
            async def _embed_fn(text: str) -> list[float]:
                result = await _embeddings.embed([text])
                return result[0] if result else []
            _embedder = _embed_fn
        service = PlanMemoryService(
            retriever=retriever, plan_learning=_plan_learning, embedder=_embedder,
        )
        pm_result = await service.search(
            query=query,
            complexity=complexity,
            tenant_id=state.get("uid") or "global",
        )
    except Exception as exc:
        logger.debug(f"[plan] memory search failed: {exc}, proceeding to planner")
        return {"plan_memory_hit": False}

    plan_memory = pm_result.get("plan_memory")
    if not plan_memory:
        logger.info("[plan] no similar plan found, proceeding to planner")
        return {"plan_memory_hit": False}

    top_plan = plan_memory[0]
    plan_json = top_plan.get("plan_json") or top_plan.get("plan")
    if not plan_json:
        return {"plan_memory_hit": False}

    similarity = float(
        top_plan.get("similarity")
        or top_plan.get("score")
        or top_plan.get("final_score")
        or top_plan.get("rrf_score")
        or 0.0
    )
    try:
        from agentportcore.engine.planning.plan_memory_service import _load_plan_memory_config
        reuse_threshold = float(_load_plan_memory_config().get("reuse_threshold", 0.85))
    except Exception:
        reuse_threshold = 0.85
    if similarity < reuse_threshold:
        logger.info(f"[plan] similarity {similarity:.2f} < {reuse_threshold}, proceeding to planner")
        return {"plan_memory_hit": False, "plan_memory_score": similarity}

    if isinstance(plan_json, str):
        import json as _json
        try:
            plan_json = _json.loads(plan_json)
        except Exception:
            return {"plan_memory_hit": False}

    logger.info(f"[plan] MEMORY_HIT: similarity={similarity:.2f}, reusing plan skeleton")
    return {
        "plan_memory_hit": True,
        "plan_memory_score": similarity,
        "plan": plan_json,
        "execution_mode": "plan_memory_reuse",
    }


async def _build_simple_plan(state: OrchestratorState) -> dict[str, Any]:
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
    return {"plan": plan, "execution_mode": "L2_simple_plan", "plan_memory_hit": False}


async def _build_llm_plan(state: OrchestratorState) -> dict[str, Any]:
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
            logger.debug(f"[plan] with_fallbacks setup failed: {exc}")

    structured_llm = llm.with_structured_output(TaskPlan)

    messages: list[Any] = [SystemMessage(content=prompt)]
    cognitive_ctx = state.get("cognitive_memory_context")
    if cognitive_ctx:
        messages.append(SystemMessage(content=f"[Relevant Memory]\n{cognitive_ctx}"))
    history = state.get("messages", [])
    if history:
        messages.extend(history[-10:])
    messages.append(HumanMessage(content=state.get("query", "")))

    plan_obj = await structured_llm.ainvoke(messages)
    plan = plan_obj.model_dump()
    return {"plan": plan, "execution_mode": "L3_full_plan", "plan_memory_hit": False}



async def security_gate_node(state: OrchestratorState, config: RunnableConfig | None = None) -> dict[str, Any]:
    """SecurityGate subgraph 集成节点 — 高危检测 + PII脱敏 + 权限校验 + 人工审批."""
    with _tracer_span("security_gate"):
        plan = state.get("plan", {}) or {}
        if not plan or not plan.get("tasks"):
            return {"security_passed": True, "blocked": False}

        try:
            sg = build_security_gate()
            sg_input = {
                "plan": plan,
                "uid": state.get("uid", ""),
                "project_id": state.get("project_id"),
                "thread_id": state.get("thread_id"),
                "run_id": state.get("run_id"),
                "complexity_level": state.get("complexity_level"),
            }
            sg_result = await sg.ainvoke(sg_input, config=config)
        except Exception as exc:
            logger.warning(f"[security_gate] subgraph invoke failed: {exc}, defaulting to pass")
            return {"security_passed": True, "blocked": False}

        blocked = sg_result.get("blocked", False)
        if blocked:
            reason = sg_result.get("block_reason", "unknown")
            logger.warning(f"[security_gate] BLOCKED: reason={reason}")
            return {
                "security_passed": False,
                "blocked": True,
                "block_reason": reason,
                "final_answer": f"⚠️ 安全门禁未通过，已阻断执行。\n原因: {reason}",
            }

        masked_plan = sg_result.get("plan")
        update: dict[str, Any] = {
            "security_passed": True,
            "blocked": False,
        }
        if masked_plan is not None:
            update["plan"] = masked_plan

        try:
            from agentportcore.engine.orchestrator.extension_registry import invoke_on_security
            ext_update = await invoke_on_security(update.get("plan") or plan, {
                "security_passed": True,
                "blocked": False,
                **sg_result,
            })
            if ext_update:
                update.update(ext_update)
        except Exception as _exc:
            logger.debug(f"[security_gate] extension on_security error: {_exc}")

        return update


async def _execute_single_task(state: OrchestratorState) -> dict[str, Any]:
    with _tracer_span("_execute_single_task", task_id=state.get("task", {}).get("task_id"), agent=state.get("task", {}).get("agent_slug")):
        task = state["task"]
        dependency_results = state.get("dependency_results", {})
        query = state.get("query", "")
        complexity = str(state.get("complexity_level", "L2"))
        uid = state.get("uid")

        progress_events: list[dict[str, Any]] = []

        async def _progress_cb(event: dict[str, Any]) -> None:
            progress_events.append(event)

        task_id = task.get("task_id", "")
        thread_id = state.get("thread_id")

        if task_id and thread_id:
            try:
                from agentportcore.engine.planning.task_progress_store import TaskProgressStore
                claimed = await TaskProgressStore().claim_task(thread_id, task_id)
                if not claimed:
                    logger.info(f"[_execute_single_task] task {task_id} already claimed by another worker, skipping")
                    return {}
            except Exception as _exc:
                logger.debug(f"[_execute_single_task] claim_task check skipped: {_exc}")

        _memory_ctx = ""
        try:
            from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

            node_agent_slug = task.get("agent_slug") or "primary"
            wm = await cognitive_orchestrator.build_context(
                agent_slug=node_agent_slug,
                current_query=f"{query}\n{task.get('description', '')}",
                conversation_thread_id=thread_id,
                uid=uid,
            )
            if wm.merged_context:
                _memory_ctx = wm.merged_context
        except Exception as _mem_exc:
            logger.debug(f"[_execute_single_task] cognitive memory build failed: {_mem_exc}")

        from agentportcore.engine.planning.execution_service import ExecutionService

        exec_service = ExecutionService()
        result_dict = await exec_service.execute_task(
            task=task,
            dependency_results=dependency_results,
            query=query,
            complexity=complexity,
            thread_id=state.get("thread_id"),
            progress_callback=_progress_cb,
            token_budget=state.get("token_budget"),
            token_used=state.get("token_used", 0),
            memory_context=_memory_ctx,
            uid=uid,
        )

        try:
            from agentportcore.engine.orchestrator.extension_registry import invoke_on_execute
            task_id_for_ext = task.get("task_id", "")
            raw_result = result_dict.get(task_id_for_ext)
            if raw_result is not None:
                processed = await invoke_on_execute(task, raw_result)
                if processed is not None and processed != raw_result:
                    result_dict = {task_id_for_ext: processed}
        except Exception as _exc:
            logger.debug(f"[_execute_single_task] extension on_execute error: {_exc}")

        try:
            from agentportcore.engine.planning.task_progress_store import TaskProgressStore
            cfg = state.get("__runnable_config__") or {}
            thread_id = cfg.get("configurable", {}).get("thread_id", "") if isinstance(cfg, dict) else ""
            if thread_id:
                task_id = task.get("task_id", "")
                final_text = result_dict.get(task_id, "")
                await TaskProgressStore().save_task_progress(
                    thread_id=thread_id,
                    task_id=task_id,
                    result=final_text,
                )
        except Exception as _exc:
            logger.debug(f"[_execute_single_task] save progress failed: {_exc}")
        task_id = task.get("task_id", "")
        return {
            "task_results": result_dict,
            "executed_tasks": [task_id] if task_id else [],
            "progress_events": progress_events,
        }


async def validate_node(state: OrchestratorState, config: RunnableConfig | None = None) -> Command:
    """Validate 节点 — 合并 evaluate + reflect (方案 2.2 六节点收敛).

    内部完成:
      1. quality_gate_check 六维度校验
      2. LLM 评分
      3. 震荡检测 (3次无提升/循环回到旧方案)
      4. 增量修改 or 全量重规划
      5. Command(goto=END) 或 Command(goto="plan") 驱动循环
    """
    from langchain_core.messages import HumanMessage, SystemMessage

    update: dict[str, Any] = {}

    cfg_max_iter = _get_config_value(config, "max_iterations")
    if cfg_max_iter is not None:
        max_iterations = cfg_max_iter
    else:
        max_iterations = state.get("max_iterations", 5)

    try:
        from agentportcore.engine.orchestrator.loop_engineering import LoopEngineer
        run_id = state.get("run_id")
        current_cost = 0.0
        if run_id:
            from agentportcore.engine.infrastructure.audit.token_budget import token_budget_manager
            report = token_budget_manager.estimate_cost(run_id)
            if report:
                current_cost = report.estimated_cost_usd
        loop_engineer = LoopEngineer()
        await loop_engineer.load()
        cost_status = loop_engineer.check_cost(current_cost)
        if cost_status == "HARD_BLOCK":
            update["final_answer"] = (
                f"⚠️ 成本硬限制已触发 (${current_cost:.2f} >= 硬限制)，执行已终止。"
            )
            return Command(goto=END, update=update)
        if cost_status == "SOFT_WARN":
            logger.warning(f"[validate] cost soft limit warning: ${current_cost:.2f}")

        complexity_level = state.get("complexity_level", "L1")
        tier_status = loop_engineer.check_cost_by_complexity(current_cost, complexity_level)
        if tier_status == "TIER_BLOCK":
            update["final_answer"] = (
                f"⚠️ 复杂度{complexity_level}分层成本限制已触发 (${current_cost:.2f})，执行已终止。"
            )
            return Command(goto=END, update=update)
        if tier_status == "TIER_WARN":
            logger.warning(f"[validate] tier cost warning: level={complexity_level} cost=${current_cost:.2f}")
    except Exception as _exc:
        logger.debug(f"[validate] cost check skipped: {_exc}")

    task_results = state.get("task_results", {})
    if task_results:
        from agentportcore.engine.domain.entities.task_result import TaskStatus, task_status_of

        total = len(task_results)
        errors = sum(
            1 for v in task_results.values()
            if task_status_of(v) in (TaskStatus.ERROR, TaskStatus.SKIPPED)
        )
        failure_rate = errors / total if total > 0 else 0.0
        if failure_rate > 0.5:
            update.update({
                "evaluation_score": 3.0,
                "evaluation_feedback": f"{errors}/{total} 任务执行失败，需重新规划。",
                "needs_reflection": True,
            })

    plan_data = state.get("plan")
    if plan_data:
        try:
            from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts
            conflicts = detect_resource_conflicts(plan_data)
            if conflicts:
                conflict_msgs = [
                    f"{c.get('type', 'conflict')}: {c.get('task_a')} vs {c.get('task_b')} on {c.get('resource')}"
                    for c in conflicts
                ]
                logger.warning(f"[validate] {len(conflicts)} resource conflicts detected: {conflict_msgs}")
                update["resource_conflicts"] = conflicts
                penalty = min(2.0, len(conflicts) * 0.5)
                update["conflict_penalty"] = penalty
        except Exception as _exc:
            logger.debug(f"[validate] resource conflict check skipped: {_exc}")

    qg_passed, qg_reasons = quality_gate_check(
        state=state,
        plan=state.get("plan"),
        task_results=task_results,
        max_iterations=max_iterations,
    )

    from agentportcore.engine.planning.model_router import ModelRouter
    router = ModelRouter()
    route_cfg = await router.route(state.get("complexity_level", "L2"))
    llm = llm_gateway.get_chat_model(
        model=route_cfg.get("model"),
        temperature=0.0,
    )
    plan_data = state.get("plan")
    if plan_data:
        plan = TaskPlan(**plan_data)
        from agentportcore.engine.domain.entities.task_result import task_result_to_text
        synthesis_result = task_result_to_text(state["task_results"].get(plan.synthesis_task_id, ""))
    else:
        synthesis_result = state.get("final_answer", "")

    eval_msg = f"""原始问题:
{state.get('query', '')}

子任务执行结果:
{_format_deps(task_results)}

综合结果:
{synthesis_result}

当前迭代: {state.get('iteration', 0)} / {max_iterations}

请评分(0-10, 7分以上直接采纳, 5-6分建议增量修改, <5分建议全量重规划)并给出反馈。"""

    messages: list[Any] = [SystemMessage(content=EVALUATOR_PROMPT)]
    history = list(state.get("messages") or [])
    if history:
        messages.extend(history)
    messages.append(HumanMessage(content=eval_msg))

    try:
        from langchain_core.messages import trim_messages as _trim_messages
        max_tokens = route_cfg.get("max_tokens") or 8000
        trimmed = _trim_messages(
            messages,
            max_tokens=max_tokens,
            token_counter=llm.get_num_tokens if hasattr(llm, "get_num_tokens") else len,
            strategy="last",
            include_system=True,
        )
        if isinstance(trimmed, list):
            messages = trimmed
    except Exception as _exc:
        logger.debug(f"[validate] trim_messages skipped: {_exc}")

    response = await llm.ainvoke(messages)
    score = _parse_score(response.content)

    if not qg_passed:
        penalty = min(2.0, len(qg_reasons) * 0.5)
        score = max(0.0, score - penalty)

    conflict_penalty = update.pop("conflict_penalty", 0.0)
    if conflict_penalty > 0:
        score = max(0.0, score - conflict_penalty)

    try:
        from agentportcore.engine.planning.confidence_gate import get_confidence_gate
        cg = get_confidence_gate()
        csr = state.get("constraint_satisfaction_rate")
        if csr is None:
            csr = 1.0 if qg_passed else 0.5
        confidence_score, confidence_passed = cg.evaluate(
            plan_data or {},
            constraint_satisfaction_rate=float(csr),
            executability_score=min(1.0, score / 10.0),
        )
        update["confidence_score"] = confidence_score
        if not confidence_passed:
            need_replan, degrade = cg.should_replan(state.get("iteration", 0), confidence_passed)
            if degrade:
                logger.warning(f"[validate] confidence gate degraded to sequential: score={confidence_score:.2f}")
            elif need_replan:
                logger.warning(f"[validate] confidence gate not passed, will replan: score={confidence_score:.2f}")
                score = min(score, 4.0)
    except Exception as _exc:
        logger.debug(f"[validate] confidence_gate skipped: {_exc}")

    score_history = list(state.get("score_history", []))
    score_history.append(score)
    score_history = score_history[-10:]

    plan_hashes = list(state.get("plan_hashes", []))
    if plan_data:
        import hashlib
        plan_hash = hashlib.md5(json.dumps(plan_data, sort_keys=True, default=str).encode()).hexdigest()[:12]
        plan_hashes.append(plan_hash)
        plan_hashes = plan_hashes[-10:]

    if plan_data:
        try:
            from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
            from agentportcore.engine.planning.plan_memory_service import PlanMemoryService

            executed_tasks = list(state.get("executed_tasks", []))
            deviation = PlanMemoryService.collect_plan_execution_deviation(
                plan=plan_data, executed_tasks=executed_tasks,
            )
            success = score >= 7.0
            retriever = PlanMemoryRetriever()
            try:
                from agentportcore.engine.application import deps
                _plan_learning = deps.plan_learning
            except Exception:
                _plan_learning = None
            pm_service = PlanMemoryService(retriever=retriever, plan_learning=_plan_learning)
            asyncio.create_task(
                pm_service.write_feedback(
                    plan_id=state.get("plan_memory_id") or plan_data.get("plan_id"),
                    success=success,
                    actual_steps=deviation.get("executed_task_count", 0),
                    expected_steps=deviation.get("expected_task_count", 0),
                    error_type=None if success else "low_score",
                    task_type=state.get("complexity_level", "unknown"),
                )
            )
        except Exception as _exc:
            logger.debug(f"[Validate] plan_memory feedback write failed: {_exc}")

    update.update({
        "evaluation_score": score,
        "evaluation_feedback": response.content,
        "score_history": score_history,
        "plan_hashes": plan_hashes,
    })

    iteration = state.get("iteration", 0)

    if score >= 7.0 or iteration >= max_iterations:
        final_answer = state.get("final_answer", "")
        if not final_answer and plan_data:
            synth_id = plan_data.get("synthesis_task_id", "")
            from agentportcore.engine.domain.entities.task_result import task_result_to_text
            final_answer = task_result_to_text(task_results.get(synth_id, ""))
        if score >= 7.0:
            update["final_answer"] = final_answer
            return Command(goto=END, update=update)

    if iteration >= 2 and len(score_history) >= 3:
        recent = score_history[-3:]
        improvement = recent[-1] - recent[0]
        if improvement < 1.0:
            from agentportcore.engine.infrastructure.observability.alert_service import (
                AlertCategory,
                AlertSeverity,
                fire_and_forget_alert,
            )
            fire_and_forget_alert(
                title="Plan replan oscillation detected",
                message=f"score_history={score_history}, improvement={improvement:.2f} < 1.0 over 3 iterations",
                category=AlertCategory.PLAN_REPLAN_OSCILLATION,
                severity=AlertSeverity.WARNING,
                extra={"run_id": state.get("run_id", ""), "score_history": score_history},
            )
            rollback_count = state.get("rollback_count", 0)
            if rollback_count < 1 and plan_data:
                best_idx = score_history.index(max(score_history))
                best_plan = None
                try:
                    from agentportcore.engine.orchestrator.unified_orchestrator import build_unified_orchestrator
                    _hist_graph = await build_unified_orchestrator()
                    best_score_val = -1.0
                    async for _hist in _hist_graph.aget_state_history(config):
                        _vals = _hist.values if hasattr(_hist, "values") else {}
                        _s = float(_vals.get("evaluation_score", 0.0) or 0.0)
                        if _s > best_score_val:
                            best_score_val = _s
                            best_plan = _vals.get("plan")
                except Exception as _he:
                    logger.debug(f"[Validate] get_state_history rollback failed: {_he}")
                if not best_plan:
                    best_plan = state.get("plan_snapshot")
                if best_plan and best_idx < len(score_history) - 1:
                    logger.info(f"[Validate] oscillation detected, rolling back to best plan (idx={best_idx}, score={score_history[best_idx]:.1f})")
                    update.update({
                        "plan": best_plan,
                        "rollback_count": rollback_count + 1,
                        "evaluation_feedback": f"[震荡回退] 恢复第{best_idx}轮最佳方案(score={score_history[best_idx]:.1f})重新执行。",
                    })
                    return Command(goto="execute_waves", update=update)
            final_answer = state.get("final_answer", "")
            if not final_answer and plan_data:
                synth_id = plan_data.get("synthesis_task_id", "")
                from agentportcore.engine.domain.entities.task_result import task_result_to_text
                final_answer = task_result_to_text(task_results.get(synth_id, ""))
            update["final_answer"] = (
                f"⚠️ 重规划震荡超限，已终止迭代。最近分数: {score_history}，无实质改善。\n\n"
                f"以下是当前最佳结果：\n\n{final_answer}"
            )
            return Command(goto=END, update=update)

    if iteration >= 3 and len(plan_hashes) >= 4:
        recent_hashes = plan_hashes[-4:]
        if len(recent_hashes) != len(set(recent_hashes)):
            from agentportcore.engine.infrastructure.observability.alert_service import (
                AlertCategory,
                AlertSeverity,
                fire_and_forget_alert,
            )
            fire_and_forget_alert(
                title="Plan reverse oscillation detected",
                message=f"plan returned to previous version, hashes={plan_hashes[-4:]}",
                category=AlertCategory.PLAN_REPLAN_OSCILLATION,
                severity=AlertSeverity.WARNING,
                extra={"run_id": state.get("run_id", ""), "plan_hashes": plan_hashes[-4:]},
            )
            update["final_answer"] = "⚠️ 重规划出现循环（反复回到同一方案），已终止。请尝试重新描述需求后重试。"
            return Command(goto=END, update=update)

    reflect_llm = llm_gateway.get_chat_model(
        model=route_cfg.get("model"),
        temperature=0.3,
    )
    if score >= 5.0:
        reflection_prompt = REFLECTION_PROMPT.format(
            plan_json=TaskPlan(**plan_data).model_dump_json(indent=2) if plan_data else "{}",
            execution_summary=_format_deps(task_results),
            score=score,
            feedback=response.content,
        )
        structured_llm = llm_gateway.structured(reflect_llm, TaskPlan)
        new_plan_obj = await structured_llm.ainvoke([
            SystemMessage(content=reflection_prompt),
            HumanMessage(content=f"请修改Plan (score={score}/10, iteration={iteration+1}), 保留已成功的 task_results, 修改失败/不充分的部分"),
        ])
        update["plan"] = new_plan_obj.model_dump()
        update["plan_snapshot"] = new_plan_obj.model_dump()
        update["iteration"] = iteration + 1
    else:
        agent_caps = await _get_agent_caps_for_prompt()
        planner_prompt = PLANNER_SYSTEM_PROMPT.format(agent_capabilities=agent_caps)
        structured_llm = llm_gateway.structured(reflect_llm, TaskPlan)
        new_plan_obj = await structured_llm.ainvoke([
            SystemMessage(content=planner_prompt),
            HumanMessage(content=f"""{state.get('query', '')}

[上一轮失败反思 — 全量重规划]
score: {score}/10
feedback:
{response.content}

iteration={iteration+1}/{max_iter}
请重新规划。"""),
        ])
        update["plan"] = new_plan_obj.model_dump()
        update["plan_snapshot"] = new_plan_obj.model_dump()
        update["iteration"] = iteration + 1
        update["task_results"] = {}

    return Command(goto="plan", update=update)


async def deep_dispatch_node(state: OrchestratorState, config: RunnableConfig | None = None) -> Command:
    with _tracer_span("deep_dispatch"):
        sub_query = state.get("query", "")
        logger.info(f"[deep_dispatch] spawning sub-orchestrator for: {sub_query[:80]}")
        try:
            sub_graph = build_unified_orchestrator()
            thread_id = f"deep_{state.get('thread_id', 'root')}_{hash(sub_query) % 100000}"
            sub_input = {"query": sub_query, "messages": []}
            if state.get("uid"):
                sub_input["uid"] = state["uid"]
            sub_result = await sub_graph.ainvoke(
                sub_input,
                config={"configurable": {"thread_id": thread_id, "uid": state.get("uid")}},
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


def _build_sends_from_plan(
    plan: dict[str, Any],
    skip_tasks: set[str] | None = None,
    executed_tasks: set[str] | None = None,
    tenant_id: str | None = None,
) -> list[Send]:
    from agentportcore.engine.planning.execution_service import ExecutionService

    if isinstance(plan, dict) and tenant_id:
        for t in plan.get("tasks", []):
            if isinstance(t, dict) and "tenant_id" not in t:
                t["tenant_id"] = tenant_id
    return ExecutionService.build_sends(
        plan=plan,
        node_name="_execute_single_task",
        skip_tasks=skip_tasks,
        executed_tasks=executed_tasks,
    )


async def execute_waves_node(state: OrchestratorState, config: RunnableConfig | None = None) -> Command:
    plan_data = state.get("plan")
    if not plan_data:
        return Command(goto=END)
    plan = TaskPlan(**plan_data) if isinstance(plan_data, dict) else plan_data
    plan_dict = plan.model_dump() if hasattr(plan, "model_dump") else plan

    from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

    conflicts = detect_resource_conflicts(plan_dict)
    if conflicts:
        conflict_warnings = [
            f"{c['type']}: {c['task_a']} vs {c['task_b']} on {c['resource']}"
            for c in conflicts
        ]
        logger.warning(f"[execute_waves] {len(conflicts)} resource conflicts: {conflict_warnings}")
        from agentportcore.engine.orchestrator.conflict_negotiation import negotiate_conflicts
        negotiated_plan, ok = await negotiate_conflicts(
            plan_dict, conflicts, query=state.get("query", "")
        )
        if ok and negotiated_plan is plan_dict:
            logger.info("[execute_waves] conflicts resolved via negotiation")
        else:
            logger.warning("[execute_waves] negotiation failed, falling back to serialize")
            _serialize_conflicting_tasks(plan_dict, conflicts)

    try:
        from agentportcore.engine.planning.tool_health import get_tool_health_checker, get_schema_watcher
        health_checker = get_tool_health_checker()
        schema_watcher = get_schema_watcher()
        healthy_tools: set[str] = set()
        for task in plan_dict.get("tasks", []):
            if not isinstance(task, dict):
                continue
            tool = task.get("tool") or task.get("agent_slug") or task.get("agent") or ""
            if tool:
                if not health_checker.get_health_status(tool):
                    logger.warning(f"[execute_waves] tool={tool} unhealthy, marking task for skip")
                    task["skip_reason"] = "tool_unhealthy"
                else:
                    healthy_tools.add(tool)
        if healthy_tools:
            for task in plan_dict.get("tasks", []):
                if not isinstance(task, dict):
                    continue
                tid = task.get("task_id", "")
                tool = task.get("tool") or task.get("agent_slug") or task.get("agent") or ""
                if tool and tid:
                    changed = await schema_watcher.refresh_if_mismatch(tid, [tool])
                    if changed:
                        logger.warning(f"[execute_waves] schema changed for task={tid}, triggering replan")
                        return Command(goto="plan", update={"needs_replan": True, "replan_reason": "tool_schema_changed"})
    except Exception as _exc:
        logger.debug(f"[execute_waves] tool_health/schema check skipped: {_exc}")

    thread_id = ""
    if config and config.get("configurable", {}).get("thread_id"):
        thread_id = config["configurable"]["thread_id"]

    completed_tasks: list[str] = []
    if thread_id:
        try:
            from agentportcore.engine.planning.task_progress_store import TaskProgressStore

            completed_tasks = await TaskProgressStore().get_completed_tasks(thread_id)
        except Exception as exc:
            logger.debug(f"[execute_waves] task_progress_store init failed: {exc}")

    from agentportcore.engine.planning.execution_service import ExecutionService

    segments = ExecutionService.segment_plan(plan_dict)
    if len(segments) > 1:
        logger.info(f"[execute_waves] long plan segmented into {len(segments)} segments")
        plan_dict = segments[0]
    executed_set = set(state.get("executed_tasks", [])) | set(completed_tasks)
    skip_tasks = executed_set.copy()

    worker_id = str(state.get("run_id") or state.get("thread_id") or f"worker_{id(asyncio.get_event_loop())}")
    try:
        from agentportcore.engine.infrastructure.postgres.distributed_lock import TaskClaimManager
        claim_mgr = TaskClaimManager()
        for task in plan_dict.get("tasks", []):
            if not isinstance(task, dict):
                continue
            tid = task.get("task_id", "")
            if not tid or tid in skip_tasks:
                continue
            claimed, token = await claim_mgr.claim_task(tid, worker_id)
            if not claimed:
                logger.info(f"[execute_waves] task={tid} already claimed by another worker, skipping")
                skip_tasks.add(tid)
            else:
                task["_claim_token"] = token
    except Exception as _exc:
        logger.debug(f"[execute_waves] distributed task claim skipped: {_exc}")

    sends = _build_sends_from_plan(
        plan_dict,
        skip_tasks=skip_tasks,
        executed_tasks=executed_set,
        tenant_id=str(state.get("tenant_id") or "default"),
    )
    if not sends:
        all_tasks = [t.get("task_id") for t in plan_dict.get("tasks", []) if isinstance(t, dict)]
        if all_tasks and all(tid in executed_set for tid in all_tasks if tid):
            logger.info(f"[execute_waves] all {len(all_tasks)} tasks completed, proceeding to validate")
            return Command(goto="collaboration_consensus")
        logger.info(f"[execute_waves] no ready tasks (executed={len(executed_set)}), proceeding to validate")
        return Command(goto="collaboration_consensus")
    logger.info(f"[execute_waves] dispatching {len(sends)} parallel sends (executed={len(executed_set)}, skipped={len(skip_tasks)})")
    return Command(goto=sends)


def _serialize_conflicting_tasks(plan: dict[str, Any], conflicts: list[dict[str, Any]]) -> None:
    """资源冲突串行化 — 给冲突任务添加依赖关系.

    若 task_a 到 task_b 已有间接依赖路径, 则不添加直接依赖 (避免冗余).
    """
    task_map = {t["task_id"]: t for t in plan.get("tasks", [])}

    def _deps(t: dict[str, Any]) -> list[str]:
        d = t.get("requires")
        if d is None:
            d = t.get("depends_on")
        return list(d or [])

    def has_path(src: str, dst: str, visited: set[str] | None = None) -> bool:
        if visited is None:
            visited = set()
        if src == dst:
            return True
        if src in visited:
            return False
        visited.add(src)
        task = task_map.get(src)
        if not task:
            return False
        return any(has_path(dep, dst, visited) for dep in _deps(task))

    for c in conflicts:
        task_a = task_map.get(c["task_a"])
        task_b = task_map.get(c["task_b"])
        if not task_a or not task_b:
            continue
        if has_path(c["task_b"], c["task_a"]):
            continue
        deps_b = _deps(task_b)
        if c["task_a"] not in deps_b:
            deps_b.append(c["task_a"])
            if "requires" in task_b:
                task_b["requires"] = deps_b
            else:
                task_b["depends_on"] = deps_b


def _serialize_conflict_tasks(plan: dict[str, Any], conflict: Any) -> None:
    """ConflictManager 序列化 — 将冲突涉及任务串行化."""
    involved = getattr(conflict, "involved_tasks", [])
    if len(involved) < 2:
        return
    task_map = {t["task_id"]: t for t in plan.get("tasks", [])}
    for i in range(len(involved) - 1):
        src, dst = involved[i], involved[i + 1]
        t_src = task_map.get(src)
        t_dst = task_map.get(dst)
        if not t_src or not t_dst:
            continue
        deps = t_dst.get("requires")
        if deps is None:
            deps = t_dst.get("depends_on")
        deps = list(deps or [])
        if src not in deps:
            deps.append(src)
            if "requires" in t_dst:
                t_dst["requires"] = deps
            else:
                t_dst["depends_on"] = deps


def _add_implicit_dependency(plan: dict[str, Any], dep: dict[str, Any]) -> None:
    """补全隐式依赖 — 将 from 任务加入 to 任务的依赖列表."""
    task_map = {t["task_id"]: t for t in plan.get("tasks", [])}
    from_id = dep.get("from")
    to_id = dep.get("to")
    if not from_id or not to_id:
        return
    t_to = task_map.get(to_id)
    if not t_to:
        return
    deps = t_to.get("requires")
    if deps is None:
        deps = t_to.get("depends_on")
    deps = list(deps or [])
    if from_id not in deps:
        deps.append(from_id)
        if "requires" in t_to:
            t_to["requires"] = deps
        else:
            t_to["depends_on"] = deps


def build_plan_and_execute_graph() -> Any:
    return build_unified_orchestrator()


def build_enhanced_orchestrator() -> Any:
    """向后兼容别名 — EnhancedOrchestrator 已收敛到 UnifiedOrchestrator."""
    return build_unified_orchestrator()


def run_plan_and_execute(*args, **kwargs) -> Any:
    return run_unified_orchestrator(*args, **kwargs)


def _route_after_analyze(state: OrchestratorState) -> str:
    clarity = state.get("clarity_level", "clear")
    if clarity == "too_vague":
        return END
    level = state.get("complexity_level", "L2")
    needs_deep = state.get("needs_deep_search", False)
    if needs_deep:
        return "deep_dispatch"
    if level == "L1":
        return "direct_run"
    return "plan"


async def build_unified_orchestrator() -> Any:
    sg = StateGraph(OrchestratorState)

    sg.add_node("analyze", analyze_node)
    sg.add_node("direct_run", direct_run_node)
    sg.add_node("plan", plan_node)
    sg.add_node("plan_review", plan_review_node)
    sg.add_node("security_gate", security_gate_node)
    sg.add_node("execute_waves", execute_waves_node)
    sg.add_node("_execute_single_task", _execute_single_task)
    sg.add_node("validate", validate_node)
    sg.add_node("collaboration_consensus", collaboration_consensus_node)
    sg.add_node("deep_dispatch", deep_dispatch_node)

    sg.add_edge(START, "analyze")

    sg.add_conditional_edges("analyze", _route_after_analyze)
    sg.add_edge("deep_dispatch", END)
    sg.add_edge("direct_run", END)

    def _route_after_plan(state: OrchestratorState) -> str:
        passed = state.get("validation_passed", True)
        if not passed:
            return END
        return "plan_review"

    sg.add_conditional_edges("plan", _route_after_plan)

    def _route_after_plan_review(state: OrchestratorState) -> str:
        if state.get("needs_replan"):
            return "plan"
        return "security_gate"

    sg.add_conditional_edges("plan_review", _route_after_plan_review)

    def _route_after_security_gate(state: OrchestratorState) -> str:
        if state.get("blocked", False):
            return END
        return "execute_waves"

    sg.add_conditional_edges("security_gate", _route_after_security_gate)

    def _route_after_collaboration(state: OrchestratorState) -> str:
        if state.get("collaboration_skipped"):
            return "validate"
        if state.get("collaboration_consensus"):
            return "validate"
        if state.get("collaboration_fallback"):
            return "validate"
        if state.get("needs_replan"):
            return "plan"
        return "validate"

    sg.add_conditional_edges("collaboration_consensus", _route_after_collaboration)

    sg.add_edge("_execute_single_task", "execute_waves")

    settings = get_settings()
    checkpointer = None
    try:
        from agentportcore.engine.infrastructure.checkpoint.shared_checkpointer import (
            get_shared_checkpointer,
        )
        checkpointer = await get_shared_checkpointer()
        logger.info("[UnifiedOrchestrator] shared checkpointer (pooled) enabled")
    except Exception as exc:
        logger.warning(f"[UnifiedOrchestrator] checkpointer init failed: {exc}, continuing without persistence")
        checkpointer = None

    graph = sg.compile(checkpointer=checkpointer)
    return graph


def _get_config_value(config: RunnableConfig | None, key: str, default: Any = None) -> Any:
    """优先从 LangGraph configurable 读取运行配置, 回退到默认值."""
    if not config:
        return default
    configurable = config.get("configurable") or {}
    if key in configurable:
        return configurable[key]
    return default


_message_histories: dict[str, Any] = {}


def _get_session_history(session_id: str) -> Any:
    """RunnableWithMessageHistory 历史存储工厂 — 按 thread_id 隔离消息历史."""
    from langchain_core.chat_history import InMemoryChatMessageHistory

    if session_id not in _message_histories:
        _message_histories[session_id] = InMemoryChatMessageHistory()
    return _message_histories[session_id]


def _wrap_with_message_history(graph: Any) -> Any:
    """用官方 RunnableWithMessageHistory 包装 graph, 消息历史按 thread_id 自动管理."""
    from langchain_core.runnables.history import RunnableWithMessageHistory

    return RunnableWithMessageHistory(
        graph,
        get_session_history=_get_session_history,
        input_messages_key="messages",
        history_messages_key="messages",
    )


async def run_unified_orchestrator(
    query: str,
    thread_id: str | None = None,
    messages: list[AnyMessage] | None = None,
    max_iterations: int | None = None,
    uid: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    graph = await build_unified_orchestrator()
    runnable = _wrap_with_message_history(graph)

    max_iters = max_iterations or getattr(settings, "planner_max_iterations", 5)
    tid = thread_id or f"orch_{hashlib.md5(query.encode()).hexdigest()[:12]}"

    if messages:
        history = _get_session_history(tid)
        history.add_messages(messages)

    initial_state: OrchestratorState = {
        "query": query,
        "messages": [],
        "plan": {},
        "task_results": {},
        "iteration": 0,
        "max_iterations": max_iters,
        "evaluation_score": 0.0,
        "evaluation_feedback": "",
        "final_answer": "",
    }
    if uid:
        initial_state["uid"] = uid

    run_config = {"configurable": {"thread_id": tid, "session_id": tid, "max_iterations": max_iters}}
    if uid:
        run_config["configurable"]["uid"] = uid
    final_state = await runnable.ainvoke(initial_state, config=run_config)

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


async def stream_unified_orchestrator(
    query: str,
    thread_id: str | None = None,
    messages: list[AnyMessage] | None = None,
    max_iterations: int | None = None,
):
    """流式执行编排器 — 逐节点产出中间状态 (LangGraph streaming).

    Yields dicts with "node" (节点名) 和 "state" (当前状态快照).
    客户端可实时展示规划/执行进度.
    """
    settings = get_settings()
    graph = await build_unified_orchestrator()
    runnable = _wrap_with_message_history(graph)

    max_iters = max_iterations or getattr(settings, "planner_max_iterations", 5)
    tid = thread_id or f"orch_{hashlib.md5(query.encode()).hexdigest()[:12]}"

    if messages:
        history = _get_session_history(tid)
        history.add_messages(messages)

    initial_state: OrchestratorState = {
        "query": query,
        "messages": [],
        "plan": {},
        "task_results": {},
        "iteration": 0,
        "max_iterations": max_iters,
        "evaluation_score": 0.0,
        "evaluation_feedback": "",
        "final_answer": "",
    }

    config = {"configurable": {"thread_id": tid, "session_id": tid, "max_iterations": max_iters}}
    async for event in runnable.astream(initial_state, config=config, stream_mode="updates"):
        for node_name, state_update in event.items():
            yield {"node": node_name, "state": state_update}


OrchestratorRun = run_unified_orchestrator
OrchestratorStream = stream_unified_orchestrator
BuildOrchestrator = build_unified_orchestrator