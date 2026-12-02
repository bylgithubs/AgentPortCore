from __future__ import annotations

import time
from typing import Any

from agentportcore.engine.application.use_cases.dag_exec import (
    _execute_single_node,
    topological_sort,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.entities.task_result import task_result_to_text


async def get_dag_snapshot(dag_thread_id: str) -> dict[str, Any]:
    """获取 DAG 执行的完整快照（debug 工具核心）

    包含：plan 拓扑、节点状态、已存结果、wave 执行时间线
    """
    from agentportcore.engine.application.dag_session_adapter import DagSessionAdapter

    adapter = DagSessionAdapter(force_memory=True)

    session = await adapter.get_session(dag_thread_id)
    if session is None:
        return {"dag_thread_id": dag_thread_id, "error": "SESSION_NOT_FOUND"}

    plan = session.get("dag_plan") or session

    waves = plan.get("waves", []) if isinstance(plan, dict) else plan.waves
    nodes = plan.get("nodes", []) if isinstance(plan, dict) else [
        {
            "node_id": n.node_id,
            "agent_slug": n.agent_slug,
            "status": n.status,
            "depends_on": n.depends_on,
            "result_preview": (task_result_to_text(n.result)[:200] if getattr(n, "result", None) else None),
            "error": getattr(n, "error", None),
        }
        for n in (plan.nodes if isinstance(plan, DagPlan) else [])
    ]

    _wave_timeline = []
    for wave_idx, wave_node_ids in enumerate(waves):
        wave_completed = sum(
            1 for n in nodes
            if isinstance(n, dict) and n.get("node_id") in wave_node_ids and n.get("status") == "completed"
        )
        wave_failed = sum(
            1 for n in nodes
            if isinstance(n, dict) and n.get("node_id") in wave_node_ids and n.get("status") == "failed"
        )
        wave_total = len(wave_node_ids)
        _wave_timeline.append({
            "wave_idx": wave_idx,
            "total": wave_total,
            "completed": wave_completed,
            "failed": wave_failed,
            "pending": wave_total - wave_completed - wave_failed,
            "node_ids": wave_node_ids,
        })

    return {
        "dag_thread_id": dag_thread_id,
        "status": session.get("status", "unknown"),
        "replan_round": session.get("replan_round", 0),
        "plan_type": session.get("plan_type", "dag"),
        "complexity_level": session.get("complexity_level", "L2"),
        "total_waves": len(waves),
        "node_count": len(nodes) if isinstance(nodes, list) else 0,
        "nodes": nodes,
        "wave_timeline": _wave_timeline,
        "parent_run_id": session.get("parent_run_id"),
        "final_output": session.get("final_output"),
        "captured_at": time.time(),
    }


async def debug_dag_step(
    dag_thread_id: str,
    node_id: str,
    *,
    run_handler: Any = None,
    agent_context: dict | None = None,
) -> dict[str, Any]:
    """单步 debug：执行指定 node，返回中间结果快照

    开发期工具，支持逐节点 debug 和上下文检查.
    """
    from agentportcore.engine.application.dag_session_adapter import DagSessionAdapter

    adapter = DagSessionAdapter(force_memory=True)

    session = await adapter.get_session(dag_thread_id)
    if session is None:
        return {"dag_thread_id": dag_thread_id, "error": "SESSION_NOT_FOUND", "node_id": node_id}

    plan = session.get("dag_plan")
    if plan is None:
        return {"error": "PLAN_NOT_FOUND", "node_id": node_id}

    if isinstance(plan, dict):
        node_list = plan.get("nodes", [])
        node = next((n for n in node_list if (n.get("node_id") if isinstance(n, dict) else n.node_id) == node_id), None)
        if node is None:
            return {"error": "NODE_NOT_FOUND", "node_id": node_id}
        if isinstance(node, dict):
            node = DagNode(
                node_id=node.get("node_id", node_id),
                agent_slug=node.get("agent_slug", "unknown"),
                description=node.get("description", ""),
                task_description=node.get("task_description"),
                depends_on=node.get("depends_on", []),
                config_instance_id=node.get("config_instance_id"),
                assigned_by=node.get("assigned_by"),
            )
    else:
        node_list = getattr(plan, "nodes", [])
        node = next((n for n in node_list if getattr(n, "node_id", None) == node_id), None)
        if node is None:
            return {"error": "NODE_NOT_FOUND", "node_id": node_id}

    results: dict[str, Any] = {}

    if run_handler is not None:
        try:
            output = await _execute_single_node(node, results, run_handler)
            return {
                "dag_thread_id": dag_thread_id,
                "node_id": node_id,
                "status": "completed",
                "output_preview": task_result_to_text(output)[:500] if output else None,
                "context_snapshot": {k: (task_result_to_text(v)[:200]) for k, v in results.items()},
            }
        except Exception as exc:
            return {
                "dag_thread_id": dag_thread_id,
                "node_id": node_id,
                "status": "failed",
                "error": str(exc)[:500],
                "context_snapshot": {k: (task_result_to_text(v)[:200]) for k, v in results.items()},
            }

    return {
        "dag_thread_id": dag_thread_id,
        "node_id": node_id,
        "status": "debug_ready",
        "agent_slug": node.agent_slug,
        "depends_on": node.depends_on,
        "message": "Provide run_handler to execute this node",
    }


async def replay_dag_session(
    dag_thread_id: str,
    *,
    from_node: str | None = None,
    skip_completed: bool = True,
    run_handler: Any = None,
    agent_context: dict | None = None,
) -> dict[str, Any]:
    """DAG Plan Replay — 从持久化 session 重新执行

    开发期核心工具：
    1. 找到之前失败的 session
    2. 从失败节点（或指定 from_node）继续执行
    3. skip_completed=True 跳过已成功节点，复用其结果
    4. 重新规划失败节点的上游依赖（可选）
    """
    from agentportcore.engine.application.dag_session_adapter import DagSessionAdapter

    adapter = DagSessionAdapter(force_memory=True)

    session = await adapter.get_session(dag_thread_id)
    if session is None:
        return {"dag_thread_id": dag_thread_id, "error": "SESSION_NOT_FOUND"}

    plan = session.get("dag_plan")
    if plan is None:
        return {"error": "PLAN_NOT_FOUND"}

    t0 = time.perf_counter()

    if isinstance(plan, dict):
        _nodes_raw = plan.get("nodes", [])
        _waves = plan.get("waves", [])
        _node_objs: list[DagNode] = []
        _node_states: dict[str, dict] = {}
        for raw in _nodes_raw:
            if isinstance(raw, DagNode):
                _node_objs.append(raw)
            else:
                dn = DagNode(
                    node_id=raw.get("node_id", ""),
                    agent_slug=raw.get("agent_slug", "unknown"),
                    depends_on=raw.get("depends_on", []),
                    description=raw.get("description", ""),
                    task_description=raw.get("task_description"),
                    config_instance_id=raw.get("config_instance_id"),
                    assigned_by=raw.get("assigned_by"),
                )
                dn.status = raw.get("status", "pending")
                _node_states[dn.node_id] = raw
                _node_objs.append(dn)
        dag_plan = DagPlan(nodes=_node_objs, waves=_waves, plan_type=session.get("plan_type", "dag"))
    else:
        dag_plan = plan
        _node_states = {n.node_id: {"status": n.status} for n in dag_plan.nodes}

    completed: set[str] = set()
    if skip_completed:
        for n in dag_plan.nodes:
            if _node_states.get(n.node_id, {}).get("status") == "completed":
                completed.add(n.node_id)

    if from_node:
        if from_node not in {n.node_id for n in dag_plan.nodes}:
            return {"error": "FROM_NODE_NOT_FOUND", "node_id": from_node}

        dependents_of_target = topological_sort(
            [
                {"node_id": n.node_id, "depends_on": n.depends_on}
                for n in dag_plan.nodes
            ]
        )
        _cut = False
        keep_node_ids: list[str] = []
        for nid in dependents_of_target:
            if nid == from_node:
                _cut = True
            if _cut:
                keep_node_ids.append(nid)

        keep_set = set(keep_node_ids)
        dag_plan.nodes = [n for n in dag_plan.nodes if n.node_id in keep_set]
        dag_plan.waves = [
            [nid for nid in w if nid in keep_set]
            for w in dag_plan.waves
        ]
        dag_plan.waves = [w for w in dag_plan.waves if w]
        completed = {nid for nid in completed if nid in keep_set}

    results: dict[str, Any] = {}
    for n in dag_plan.nodes:
        if n.node_id in completed and skip_completed:
            results[n.node_id] = _node_states.get(n.node_id, {}).get("result", f"[skipped, agent={n.agent_slug}]")

    replayed_count = len(dag_plan.nodes) - len(completed) if skip_completed else len(dag_plan.nodes)

    if run_handler is not None:
        from agentportcore.engine.application.use_cases.dag_exec import _execute_dag_waves

        partial_results = await _execute_dag_waves(
            dag_plan,
            run_handler,
            run_id=dag_thread_id,
            agent_context=agent_context,
        )
        results.update(partial_results)

        for node_id, output in partial_results.items():
            await adapter.update_node_result(dag_thread_id, node_id, {"output": task_result_to_text(output)[:1000]})

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    return {
        "dag_thread_id": dag_thread_id,
        "replay_mode": "resume" if from_node is None else f"from_{from_node}",
        "skipped_completed": skip_completed,
        "total_nodes": len(dag_plan.nodes),
        "replayed_nodes": replayed_count,
        "skipped_nodes": len(completed) if skip_completed else 0,
        "waves": len(dag_plan.waves),
        "elapsed_ms": elapsed_ms,
        "results_preview": {k: (task_result_to_text(v)[:200] if v else None) for k, v in results.items()},
        "status": "replay_completed" if run_handler else "replay_planned",
    }
