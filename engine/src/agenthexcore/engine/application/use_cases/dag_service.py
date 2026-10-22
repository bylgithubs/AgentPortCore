from __future__ import annotations

import asyncio
import inspect
from typing import Any

from agenthexcore.engine.domain.entities.dag import DagNode, DagPlan
from loguru import logger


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


async def _check_cancelled(cancel_checker: Any | None) -> bool:
    if cancel_checker is None:
        return False
    if inspect.iscoroutinefunction(cancel_checker):
        return await cancel_checker()
    result = cancel_checker()
    if asyncio.iscoroutine(result):
        return await result
    return bool(result)


async def execute_dag(
    plan: DagPlan,
    run_handler: Any,
    cancel_checker: Any | None = None,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    node_map = {n.node_id: n for n in plan.nodes}

    for wave in plan.waves:
        if await _check_cancelled(cancel_checker):
            logger.info(f"DAG execution cancelled during wave {wave}")
            break

        wave_tasks = []
        for node_id in wave:
            node = node_map[node_id]
            node.status = "running"
            wave_tasks.append(_execute_single_node(node, results, run_handler))

        wave_results = await asyncio.gather(*wave_tasks, return_exceptions=True)
        for node_id, result in zip(wave, wave_results, strict=False):
            node = node_map[node_id]
            if isinstance(result, Exception):
                node.status = "failed"
                node.error = str(result)
                logger.error(f"DAG node {node_id} failed: {result}")
            else:
                node.status = "completed"
                node.result = result
                results[node_id] = result

    if plan.verify_node and not await _check_cancelled(cancel_checker):
        plan.verify_node.status = "running"
        try:
            plan.verify_node.result = await run_handler(plan.verify_node, results)
            plan.verify_node.status = "completed"
        except Exception as exc:
            plan.verify_node.status = "failed"
            plan.verify_node.error = str(exc)

    return results


async def _execute_single_node(node: DagNode, results: dict, run_handler: Any) -> Any:
    inputs = {}
    for dep_id in node.depends_on:
        if dep_id in results:
            inputs[dep_id] = results[dep_id]
    return await run_handler(node, inputs)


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
        nodes.append(DagNode(node_id="step1", agent_slug=sub, description="First step"))
        nodes.append(
            DagNode(node_id="step2", agent_slug=primary_agent, description="Second step", depends_on=["step1"])
        )

    elif complexity_level == "L3":
        nodes.append(DagNode(node_id="analyze", agent_slug=primary_agent, description="Analyze and break down"))
        nodes.append(
            DagNode(
                node_id="implement",
                agent_slug=primary_agent,
                description="Execute implementation",
                depends_on=["analyze"],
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
        nodes.append(DagNode(node_id="plan", agent_slug=primary_agent, description="Full planning"))
        nodes.append(
            DagNode(node_id="analyze", agent_slug=primary_agent, description="Deep analysis", depends_on=["plan"])
        )
        nodes.append(
            DagNode(
                node_id="implement_a",
                agent_slug=primary_agent,
                description="Implementation A",
                depends_on=["analyze"],
            )
        )
        nodes.append(
            DagNode(
                node_id="implement_b",
                agent_slug=primary_agent,
                description="Implementation B",
                depends_on=["analyze"],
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


async def verify_output(output: str, query: str, agent_slug: str) -> dict[str, Any]:
    from agenthexcore.engine.agents.chatbot.graph import ChatbotAgent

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
