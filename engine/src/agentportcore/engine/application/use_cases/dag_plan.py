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
    llm_planning_enabled: bool = True,
    strict_compile: bool = False,
) -> dict[str, Any]:
    """三级阶梯规划: PlanMemory 匹配 → 固定 DAG 模板 → LLM 规划.

    返回 dict 包含:
      plan: DagPlan
      source: "plan_memory" | "fixed_template" | "llm"
      matched_plan_id / similarity
      compile_warnings / compile_errors
    """
    from agentportcore.engine.domain.dynamic.kernel_state import PlanNodeOutput

    source: str = "fixed_template"
    matched_plan_id: int | None = None
    similarity: float | None = None
    compile_warnings: list[str] = []
    compile_errors: list[str] = []
    reasoning: str | None = None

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

    if plan is None and fixed_template_enabled:
        plan = build_plan_from_query(
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            sub_agents=sub_agents,
            need_verify=need_verify,
        )
        source = "fixed_template"
        logger.info("[tiered-plan] using fixed DAG template")

    if plan is None and llm_planning_enabled:
        try:
            plan, reasoning = await _try_llm_planning(
                user_query=user_query,
                complexity_level=complexity_level,
                primary_agent=primary_agent,
            )
            if plan is not None:
                source = "llm"
                logger.info("[tiered-plan] LLM planning succeeded")
        except Exception as exc:
            logger.warning(f"[tiered-plan] LLM planning failed: {exc}")

    if plan is None:
        plan = build_plan_from_query(
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            sub_agents=sub_agents,
            need_verify=need_verify,
        )
        source = "fixed_template"
        compile_warnings.append("all planning tiers unavailable, forced fixed template fallback")

    for node in plan.nodes:
        if getattr(node, "scope", "kernel") != "kernel":
            node.scope = "kernel"

    if strict_compile:
        compile_errors, compile_warnings, optimized_plan = await _compile_plan(
            plan, user_query, complexity_level
        )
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

    return PlanNodeOutput(
        plan=plan,
        source=source,  # type: ignore[arg-type]
        matched_plan_id=matched_plan_id,
        similarity=similarity,
        compile_warnings=compile_warnings,
        compile_errors=compile_errors,
        reasoning=reasoning,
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


async def _try_llm_planning(
    *,
    user_query: str,
    complexity_level: str,
    primary_agent: str,
) -> tuple[DagPlan | None, str | None]:
    try:
        from agentportcore.engine.domain.dynamic.services.llm_native_planner import (
            LLMNativePlanner,
        )
    except Exception:
        return None, None

    try:
        planner = LLMNativePlanner()
        result = await planner.plan(
            user_query=user_query,
            complexity_level=complexity_level,
            primary_agent=primary_agent,
        )
        plan = result.get("plan") if isinstance(result, dict) else None
        reasoning = result.get("reasoning") if isinstance(result, dict) else None
        if isinstance(plan, DagPlan):
            return plan, reasoning
    except Exception as exc:
        logger.debug(f"[tiered-plan] llm planning error: {exc}")
    return None, None


async def _compile_plan(
    plan: DagPlan,
    query: str,
    complexity_level: str,
) -> tuple[list[str], list[str], DagPlan | None]:
    try:
        from agentportcore.engine.domain.dynamic.services.plan_compiler import PlanCompiler
    except Exception:
        return [], ["PlanCompiler unavailable"], None

    try:
        compiler = PlanCompiler(strict_mode=True)
        compiled = await compiler.compile(plan, query=query, complexity_level=complexity_level)
        report = compiled.validation_report
        return list(report.errors), list(report.warnings), compiled.optimized_plan
    except Exception as exc:
        return [f"compilation exception: {exc}"], [], None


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