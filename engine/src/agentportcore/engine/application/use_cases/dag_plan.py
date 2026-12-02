from __future__ import annotations

import asyncio
import inspect
from typing import Any

from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode
from loguru import logger

# dag_service 已重命名为 dag_plan，职责: DAG 规划工具函数
# execute_dag + _execute_single_node 已移至 dag_exec.py (唯一调用方)

def topological_sort(nodes: list[DagNode]) -> list[list[str]]:
    graph = {n.node_id: set() for n in nodes}
    indegree = {n.node_id: 0 for n in nodes}

    for node in nodes:
        for dep in node.depends_on:
            if dep in graph:
                graph[dep].add(node.node_id)
                indegree[node.node_id] += 1

    waves: list[list[str]] = []
    remaining = {n.node_id for n in nodes}

    while remaining:
        current_wave = sorted([nid for nid in remaining if indegree[nid] == 0])
        if not current_wave:
            logger.warning("DAG cycle detected, breaking cycle by force-executing remaining nodes")
            current_wave = sorted(remaining)
            waves.append(current_wave)
            break
        waves.append(current_wave)
        for nid in current_wave:
            remaining.discard(nid)
            for child in graph[nid]:
                indegree[child] -= 1

    return waves



async def check_cancelled(cancel_checker: Any | None) -> bool:
    if cancel_checker is None:
        return False
    if inspect.iscoroutinefunction(cancel_checker):
        return await cancel_checker()
    result = cancel_checker()
    if asyncio.iscoroutine(result):
        return await result
    return bool(result)




def build_plan_from_query(
    complexity_level: str,
    plan_type: str,
    primary_agent: str,
    sub_agents: list[str] | None = None,
    need_verify: bool = False,
) -> DagPlan:
    nodes: list[DagNode] = []

    if complexity_level == "L1":
        nodes.append(DagNode(node_id="main", agent_slug=primary_agent, description="Direct execution"))

    elif complexity_level == "L2":
        sub = sub_agents[0] if sub_agents else "ChatbotAgent"
        nodes.append(DagNode(node_id="step1", agent_slug=sub, description=f"First step ({sub})"))
        nodes.append(
            DagNode(
                node_id="step2",
                agent_slug=primary_agent,
                description="Second step",
                depends_on=["step1"],
                inherit_from=["step1"],
            )
        )

    elif complexity_level == "L3":
        sub = sub_agents or []
        nodes.append(DagNode(node_id="analyze", agent_slug=primary_agent, description="Analyze and break down"))
        impl_agent = sub[0] if sub else primary_agent
        nodes.append(
            DagNode(
                node_id="implement",
                agent_slug=impl_agent,
                description=f"Execute implementation ({impl_agent})",
                depends_on=["analyze"],
                execution_mode=ExecutionMode.ISOLATED if impl_agent != primary_agent else ExecutionMode.COLLABORATIVE,
                inherit_from=["analyze"],
                fork_context=impl_agent != primary_agent,
            )
        )
        nodes.append(
            DagNode(
                node_id="integrate",
                agent_slug=primary_agent,
                description="Integrate results",
                depends_on=["implement"],
            )
        )

    elif complexity_level == "L4":
        sub = sub_agents or []
        nodes.append(DagNode(node_id="plan", agent_slug=primary_agent, description="Full planning"))
        nodes.append(
            DagNode(node_id="analyze", agent_slug=primary_agent, description="Deep analysis", depends_on=["plan"])
        )
        impl_a_agent = sub[0] if len(sub) >= 1 else primary_agent
        impl_b_agent = sub[1] if len(sub) >= 2 else primary_agent
        nodes.append(
            DagNode(
                node_id="implement_a",
                agent_slug=impl_a_agent,
                description=f"Implementation A ({impl_a_agent})",
                depends_on=["analyze"],
                execution_mode=ExecutionMode.ISOLATED if impl_a_agent != primary_agent else ExecutionMode.COLLABORATIVE,
                inherit_from=["analyze"],
                fork_context=impl_a_agent != primary_agent,
            )
        )
        nodes.append(
            DagNode(
                node_id="implement_b",
                agent_slug=impl_b_agent,
                description=f"Implementation B ({impl_b_agent})",
                depends_on=["analyze"],
                execution_mode=ExecutionMode.ISOLATED if impl_b_agent != primary_agent else ExecutionMode.COLLABORATIVE,
                inherit_from=["analyze"],
                fork_context=impl_b_agent != primary_agent,
            )
        )
        nodes.append(
            DagNode(
                node_id="integrate",
                agent_slug=primary_agent,
                description="Integrate all",
                depends_on=["implement_a", "implement_b"],
            )
        )

    waves = topological_sort(nodes)

    verify_node = None
    if need_verify:
        verify_node = DagNode(node_id="verify", agent_slug=primary_agent, description="Verify all outputs")

    return DagPlan(
        plan_type=plan_type,
        nodes=nodes,
        waves=waves,
        verify_node=verify_node,
    )


def _fixed_template_applicable(
    *,
    complexity_level: str,
    primary_agent: str,
    sub_agents: list[str] | None,
    complexity_confidence: float | None = None,
) -> bool:
    """固定模板是否适用（与 tier3 Swarm 兜底同级二选一，模板优先）。

    优先级契约：缓存 > 模板 >= Swarm。仅当模板对当前任务「足够确定」时适用，
    否则下放 tier3 Swarm 动态编排。判定维度：
      1. 退化判定：L2/L3/L4 无可用 sub_agents（为空或全等于 primary）→ 模板
         退化为单 agent 串行，失去确定性复用价值 → 不适用。
      2. 置信度门控：complexity_confidence 低于 fixed_template_min_confidence
         视为边界模糊（LLM 无 reasoning / 启发式边界命中）→ 不适用，交 Swarm。
    L1 单节点直答模板始终适用（但 L1 通常不进入本阶梯规划）。
    """
    if complexity_level == "L1":
        return True
    if not sub_agents:
        return False
    primary = str(primary_agent).strip()
    has_distinct_sub = any(
        str(s).strip() and str(s).strip() != primary
        for s in sub_agents
    )
    if not has_distinct_sub:
        return False
    if complexity_confidence is not None:
        try:
            from agentportcore.engine.config.settings import get_settings

            _min_conf = getattr(get_settings(), "fixed_template_min_confidence", 0.65)
        except Exception:
            _min_conf = 0.65
        if float(complexity_confidence) < float(_min_conf):
            return False
    return True


def _swarm_available() -> bool:
    """Swarm 是否可用（mode != off），决定 tier3 兜底是否可触发。"""
    try:
        from agentportcore.engine.config.settings import get_settings

        return getattr(get_settings(), "swarm_mode", "off") != "off"
    except Exception:
        return False


async def build_plan_tiered(
    *,
    user_query: str,
    complexity_level: str,
    plan_type: str,
    primary_agent: str,
    sub_agents: list[str] | None = None,
    need_verify: bool = False,
    plan_memory_match_enabled: bool = True,
    fixed_template_enabled: bool = True,
    strict_compile: bool = False,
    sla_timeout_ms: float | None = None,
    complexity_confidence: float | None = None,
) -> dict[str, Any]:
    """阶梯规划: PlanMemory 匹配 → 固定 DAG 模板 → 模板保底.

    返回 dict 包含:
      plan: DagPlan | None  (source=swarm 时为 None，执行层按 source 分流)
      source: "plan_memory" | "fixed_template" | "swarm"
      matched_plan_id / similarity
      compile_warnings / compile_errors
      estimated_total_latency_ms: 编译期预估总耗时 (strict_compile 且有报告时)

    sla_timeout_ms: 编译期 SLA 避坑阈值. 若 strict_compile 预估耗时 > 阈值,
      自动降级到更简 complexity 模板重新编译, 直到满足阈值或降至 L1.
    """
    from agentportcore.engine.domain.dynamic.kernel_state import PlanNodeOutput

    source: str = "fixed_template"
    matched_plan_id: int | None = None
    similarity: float | None = None
    compile_warnings: list[str] = []
    compile_errors: list[str] = []

    plan: DagPlan | None = None

    if plan_memory_match_enabled:
        try:
            plan, matched_plan_id, similarity = await _try_plan_memory_match(
                user_query=user_query,
                complexity_level=complexity_level,
            )
            if plan is not None:
                source = "plan_memory"
                logger.info(
                    f"[tiered-plan] PlanMemory matched plan_id={matched_plan_id} "
                    f"similarity={similarity}"
                )
        except Exception as exc:
            logger.warning(f"[tiered-plan] PlanMemory match failed, fallback: {exc}")

    # tier2: 固定 DAG 模板（与 tier3 Swarm 同级二选一，模板优先）。
    # 仅当模板对当前 complexity/sub_agents 生成非退化协作计划时采用；
    # 不适用则让 tier3 Swarm 兜底接手。
    if plan is None and fixed_template_enabled and _fixed_template_applicable(
        complexity_level=complexity_level,
        primary_agent=primary_agent,
        sub_agents=sub_agents,
        complexity_confidence=complexity_confidence,
    ):
        plan = build_plan_from_query(
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            sub_agents=sub_agents,
            need_verify=need_verify,
        )
        source = "fixed_template"
        logger.info("[tiered-plan] using fixed DAG template")

    # tier3: 模板未命中/不适用 → dispatch 到 Swarm 动态编排（与模板同级兜底）。
    # 此时 plan 保持 None，由执行层按 source=swarm 分流到 SwarmAgent。
    if plan is None and _swarm_available():
        source = "swarm"
        logger.info(
            f"[tiered-plan] fixed template not applicable (complexity={complexity_level}, "
            f"sub_agents={sub_agents}), dispatching to Swarm"
        )

    # tier4（保底）: 缓存/模板/Swarm 均不可用 → 强制 fixed_template，保证规划永不失败。
    if plan is None and source != "swarm":
        plan = build_plan_from_query(
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            sub_agents=sub_agents,
            need_verify=need_verify,
        )
        source = "fixed_template"
        compile_warnings.append("all planning tiers unavailable, forced fixed template fallback")

    if plan is not None:
        for node in plan.nodes:
            if getattr(node, "scope", "kernel") != "kernel":
                node.scope = "kernel"

    estimated_total_latency_ms: float | None = None
    if strict_compile and plan is not None:
        (
            compile_errors,
            compile_warnings,
            optimized_plan,
            estimated_total_latency_ms,
        ) = await _compile_plan(plan, user_query, complexity_level)
        if compile_errors:
            logger.warning(f"[tiered-plan] compile errors in strict mode: {compile_errors}")
            from agentportcore.engine.domain.dynamic.services.plan_compiler import (
                PlanCompilationError,
            )

            raise PlanCompilationError(
                f"Plan compilation failed in strict mode: {compile_errors}"
            )
        if optimized_plan is not None:
            plan = optimized_plan

        if (
            sla_timeout_ms is not None
            and estimated_total_latency_ms is not None
            and estimated_total_latency_ms > sla_timeout_ms
        ):
            degraded = await _try_sla_degrade(
                user_query=user_query,
                plan_type=plan_type,
                primary_agent=primary_agent,
                sub_agents=sub_agents,
                need_verify=need_verify,
                current_complexity=complexity_level,
                sla_timeout_ms=sla_timeout_ms,
                original_latency_ms=estimated_total_latency_ms,
            )
            if degraded is not None:
                plan, estimated_total_latency_ms, warn = degraded
                compile_warnings.append(warn)
                logger.info(f"[tiered-plan] SLA degrade applied: {warn}")

    return PlanNodeOutput(
        plan=plan,
        source=source,  # type: ignore[arg-type]
        matched_plan_id=matched_plan_id,
        similarity=similarity,
        compile_warnings=compile_warnings,
        compile_errors=compile_errors,
        estimated_total_latency_ms=estimated_total_latency_ms,
    ).to_dict() | {"plan": plan}


async def _try_plan_memory_match(
    *,
    user_query: str,
    complexity_level: str,
) -> tuple[DagPlan | None, int | None, float | None]:
    try:
        from agentportcore.engine.application import deps

        retriever = deps.plan_memory_retriever
        embedder = deps.embeddings
    except Exception:
        return None, None, None

    if retriever is None or embedder is None:
        return None, None, None

    try:
        embedding = await asyncio.to_thread(embedder.embed_query, user_query)
    except Exception:
        return None, None, None

    try:
        rows = await retriever.retrieve(user_query, embedding, complexity=complexity_level)
    except Exception as exc:
        logger.debug(f"[tiered-plan] plan_memory retrieve error: {exc}")
        return None, None, None

    if not rows:
        return None, None, None

    top = rows[0]
    final_score = float(top.get("final_score") or 0.0)
    if final_score < 0.5:
        return None, None, None

    plan_json = top.get("plan_json")
    if not plan_json:
        return None, None, None

    plan = _dag_plan_from_json(plan_json)
    if plan is None:
        return None, None, None

    return plan, top.get("id"), final_score


async def _compile_plan(
    plan: DagPlan,
    query: str,
    complexity_level: str,
) -> tuple[list[str], list[str], DagPlan | None, float | None]:
    try:
        from agentportcore.engine.domain.dynamic.services.plan_compiler import PlanCompiler
    except Exception:
        return [], ["PlanCompiler unavailable"], None, None

    try:
        compiler = PlanCompiler(strict_mode=True)
        compiled = await compiler.compile(plan, query=query, complexity_level=complexity_level)
        report = compiled.validation_report
        estimated = float(compiled.optimization_report.estimated_total_latency_ms or 0.0)
        return list(report.errors), list(report.warnings), compiled.optimized_plan, estimated
    except Exception as exc:
        return [f"compilation exception: {exc}"], [], None, None


_COMPLEXITY_LADDER = ["L1", "L2", "L3", "L4"]


async def _try_sla_degrade(
    *,
    user_query: str,
    plan_type: str,
    primary_agent: str,
    sub_agents: list[str] | None,
    need_verify: bool,
    current_complexity: str,
    sla_timeout_ms: float,
    original_latency_ms: float,
) -> tuple[DagPlan, float, str] | None:
    """SLA 预估避坑: 逐级降级到更简 complexity 模板, 取首个满足阈值的计划.

    降级顺序: 从最接近原级别的更简级开始 (如 L4→L3→L2→L1),
    返回首个预估 latency ≤ 阈值的计划; 若全部仍超阈值, 返回最低级别的最优计划.
    已是 L1 或不在阶梯内时返回 None (不降级).
    """
    if current_complexity not in _COMPLEXITY_LADDER:
        return None
    start_idx = _COMPLEXITY_LADDER.index(current_complexity)
    if start_idx <= 0:
        return None

    best_plan: DagPlan | None = None
    best_latency: float = original_latency_ms
    for lvl in reversed(_COMPLEXITY_LADDER[:start_idx]):
        try:
            candidate = build_plan_from_query(
                complexity_level=lvl,
                plan_type=plan_type,
                primary_agent=primary_agent,
                sub_agents=sub_agents,
                need_verify=need_verify,
            )
        except Exception as exc:
            logger.debug(f"[tiered-plan] SLA degrade build_plan failed lvl={lvl}: {exc}")
            continue
        if candidate is None:
            continue
        try:
            _errors, _warns, optimized, estimated = await _compile_plan(
                candidate, user_query, lvl
            )
        except Exception as exc:
            logger.debug(f"[tiered-plan] SLA degrade compile failed lvl={lvl}: {exc}")
            continue
        if _errors:
            continue
        lat = float(estimated or 0.0)
        if optimized is not None:
            candidate = optimized
        if best_plan is None or lat < best_latency:
            best_plan = candidate
            best_latency = lat
        if lat <= sla_timeout_ms:
            return candidate, lat, (
                f"SLA预估避坑: complexity {current_complexity}→{lvl}, "
                f"预估 {original_latency_ms:.0f}ms→{lat:.0f}ms (阈值 {sla_timeout_ms:.0f}ms)"
            )

    if best_plan is not None:
        return best_plan, best_latency, (
            f"SLA预估避坑: 降至最简 complexity 仍超阈值, "
            f"{current_complexity}→{_COMPLEXITY_LADDER[0]}, "
            f"预估 {original_latency_ms:.0f}ms→{best_latency:.0f}ms "
            f"(阈值 {sla_timeout_ms:.0f}ms)"
        )
    return None


def _dag_plan_from_json(plan_json: Any) -> DagPlan | None:
    import json as _json

    if isinstance(plan_json, str):
        try:
            plan_json = _json.loads(plan_json)
        except Exception:
            return None
    if not isinstance(plan_json, dict):
        return None

    nodes_data = plan_json.get("nodes", [])
    nodes: list[DagNode] = []
    for nd in nodes_data:
        if not isinstance(nd, dict):
            continue
        node = DagNode(
            node_id=str(nd.get("node_id", "")),
            agent_slug=str(nd.get("agent_slug", "")),
            description=str(nd.get("description", "")),
            depends_on=list(nd.get("depends_on", []) or []),
            inherit_from=list(nd.get("inherit_from", []) or []),
        )
        nodes.append(node)

    if not nodes:
        return None

    waves = plan_json.get("waves") or topological_sort(nodes)
    return DagPlan(
        plan_type=str(plan_json.get("plan_type", "dag")),
        nodes=nodes,
        waves=waves,
        complexity_level=str(plan_json.get("complexity_level", "L2")),
    )


async def verify_output(output: str, query: str, agent_slug: str) -> dict[str, Any]:
    from agentportcore.engine.agents.chatbot.graph import ChatbotAgent

    agent = ChatbotAgent()
    from langchain_core.messages import HumanMessage

    verify_prompt = f"""你是一个Verify验收器。请检查以下输出是否正确回答了用户的问题。

用户问题: {query}

输出内容: {output[:3000]}

请返回:
1. passed: true/false
2. issues: 问题列表（如果有）
3. confidence: 0-1 置信度
4. suggestions: 改进建议（可选）

用JSON格式返回。"""

    graph = await agent.get_graph(context={"system_prompt": verify_prompt})
    config = {"configurable": {"thread_id": f"verify-{abs(hash(output)) % 10**16}"}}
    final_state = await graph.ainvoke({"messages": [HumanMessage(content=verify_prompt)]}, config=config)
    messages = final_state.get("messages", [])
    last_msg = messages[-1] if messages else None
    content = last_msg.content if last_msg else ""

    import json

    try:
        parsed = json.loads(content)
        return parsed
    except Exception:
        return {"passed": "passed" in content.lower() and "false" not in content.lower(), "raw": content[:500]}
