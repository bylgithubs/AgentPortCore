from __future__ import annotations

import asyncio
from typing import Any

from agentportcore.engine.application.deps import dag_state_repository, event_bus, logger
from agentportcore.engine.application.use_cases.dag_plan import DagNode, topological_sort, check_cancelled
from agentportcore.engine.application.use_cases.llm_replan import handle_node_failure_with_replan
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.entities.dag import DagPlan



async def _execute_dag_waves(
    plan: DagPlan,
    run_handler: Any,
    cancel_checker: Any | None = None,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    node_map = {n.node_id: n for n in plan.nodes}

    for wave in plan.waves:
        if await check_cancelled(cancel_checker):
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

    if plan.verify_node and not await check_cancelled(cancel_checker):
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


def _make_tracking_handler(
    *,
    run_id: str,
    base_handler: Any,
    completed_set: set[str],
    results: dict[str, str],
    failed_collector: list[tuple[str, str, str]],
) -> Any:
    async def tracked_handler(node: Any, inputs: dict) -> str:
        try:
            output = await base_handler(node, inputs)
            completed_set.add(node.node_id)
            results[node.node_id] = output
            return output
        except Exception as exc:
            failed_collector.append((node.node_id, str(exc)[:500], getattr(node, "agent_slug", "unknown")))
            await dag_state_repository.persist_node_state(run_id, node.node_id, "failed", error=str(exc)[:1000])
            await event_bus.publish(
                run_id,
                "dag_node_failed",
                {
                    "node_id": node.node_id,
                    "error": str(exc)[:300],
                    "agent_slug": getattr(node, "agent_slug", ""),
                },
            )
            raise

    return tracked_handler


async def execute_dag_with_replan(
    *,
    run_id: str,
    plan: Any,
    run_handler: Any,
    cancel_checker: Any = None,
    agent_context: dict | None = None,
    max_replans: int = 3,
) -> dict[str, str]:
    """带 LLM 重规划能力的 DAG 执行

    与原始 execute_dag 的区别：
    1. 节点失败时不是简单熔断跳过，而是触发 LLM 重新规划
    2. 重规划可以替换 Agent、调整依赖、新增节点
    3. 保留已成功的节点结果，只重新规划剩余部分
    4. 如果 LLM 重规划也失败，降级为简单跳过继续执行
    """
    settings = get_settings()
    use_llm_replan = settings.llm_replan_enabled

    completed: set[str] = set()
    failed_nodes_info: list[tuple[str, str, str]] = []
    all_results: dict[str, str] = {}

    current_plan = plan
    replan_count = 0



    for replan_count in range(max_replans + 1):
        if await check_cancelled(cancel_checker):
            break

        plan_nodes = current_plan.nodes if hasattr(current_plan, "nodes") else current_plan[0]
        plan_waves = current_plan.waves if hasattr(current_plan, "waves") else current_plan[1]

        actionable_nodes = [n for n in plan_nodes if n.node_id not in completed]

        if not actionable_nodes:
            break

        actionable_node_ids = {n.node_id for n in actionable_nodes}
        filtered_waves = []
        for wave in plan_waves:
            filtered = [nid for nid in wave if nid in actionable_node_ids]
            if filtered:
                filtered_waves.append(filtered)

        temp_plan = DagPlan(nodes=actionable_nodes, waves=filtered_waves)

        handler_with_tracking = _make_tracking_handler(
            run_id=run_id,
            base_handler=run_handler,
            completed_set=completed,
            results=all_results,
            failed_collector=failed_nodes_info,
        )

        try:
            await _execute_dag_waves(
                plan=temp_plan,
                run_handler=handler_with_tracking,
                cancel_checker=cancel_checker,
            )
        except Exception as exc:
            logger.error(f"DAG execution error: {exc}")
            break

        failed_this_round = [
            (nid, error, agent) for nid, error, agent in list(failed_nodes_info) if nid not in completed
        ]

        if not failed_this_round:
            break

        if replan_count >= max_replans or not use_llm_replan:
            logger.warning(f"max replans ({max_replans}) reached or llm_replan disabled, stopping")
            break

        last_failed_id, last_failed_error, _last_failed_agent = failed_this_round[-1]

        original_nodes_for_replan = [
            {
                "node_id": n.node_id,
                "agent_slug": n.agent_slug,
                "description": getattr(n, "description", ""),
                "depends_on": getattr(n, "depends_on", []),
            }
            for n in plan_nodes
        ]

        logger.warning(
            f"node {last_failed_id} failed, triggering LLM replan (attempt {replan_count + 1}/{max_replans})"
        )

        from agentportcore.engine.agents.registry import agent_registry

        available_agents = [a.get("id", "") for a in agent_registry.get_all()]

        replan_result = await handle_node_failure_with_replan(
            failed_node_id=last_failed_id,
            failed_error=last_failed_error,
            original_dag_nodes=original_nodes_for_replan,
            completed_results={nid: all_results.get(nid, "") for nid in completed},
            available_agents=available_agents,
            use_llm=use_llm_replan and replan_count < max_replans,
        )

        await event_bus.publish(
            run_id,
            "dag_replan",
            {
                "failed_node": last_failed_id,
                "reason": replan_result.reason,
                "new_nodes": len(replan_result.new_nodes),
                "new_waves": len(replan_result.new_waves),
            },
        )

        if not replan_result.success or not replan_result.new_nodes:
            logger.warning("replan returned empty, stopping")
            break

        new_plan_nodes = []
        for nn in replan_result.new_nodes:
            new_plan_nodes.append(
                DagNode(
                    node_id=nn["node_id"],
                    agent_slug=nn["agent_slug"],
                    description=nn.get("description", ""),
                    depends_on=nn.get("depends_on", []),
                )
            )

        for n in new_plan_nodes:
            await dag_state_repository.persist_node_state(run_id, n.node_id, "pending")

        replanned_waves = topological_sort(new_plan_nodes)
        if replanned_waves != replan_result.new_waves:
            logger.warning(
                f"LLM replan waves corrected: LLM gave {replan_result.new_waves}, "
                f"topological_sort produced {replanned_waves}"
            )

        current_plan = type(
            "ReplannedPlan",
            (),
            {
                "nodes": new_plan_nodes,
                "waves": replanned_waves,
                "verify_node": current_plan.verify_node if hasattr(current_plan, "verify_node") else None,
            },
        )()

    return all_results
