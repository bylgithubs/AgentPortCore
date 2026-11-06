from __future__ import annotations

import logging
from collections import deque
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


def preflight_dag_validate(plan: dict[str, Any]) -> dict[str, Any]:
    """规划前 DAG 预检 — 连通性 + 环检测 + 执行仿真 (实施方案 5.3).

    检查项:
      1. 无悬空依赖 (depends_on 引用的 task_id 必须存在)
      2. 无循环依赖 (DAG 拓扑排序覆盖所有节点)
      3. 全连通 (从 root 出发可达所有节点, 非 root 节点至少被一个节点依赖)
      4. 可仿真执行 (拓扑排序成功 → 任务批次列表)

    Args:
        plan: {"tasks": [TaskSpec, ...], "synthesis_task_id": "...", ...}

    Returns:
        {
            "valid": bool,
            "dangling_deps": list[str],
            "has_cycle": bool,
            "cycle_path": list[str],
            "disconnected": list[str],
            "execution_waves": list[list[str]],
            "reason": str,
        }
    """
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    if not tasks:
        return {
            "valid": False,
            "dangling_deps": [],
            "has_cycle": False,
            "cycle_path": [],
            "disconnected": [],
            "execution_waves": [],
            "reason": "empty_plan",
        }

    task_map: dict[str, dict[str, Any]] = {}
    for t in tasks:
        if isinstance(t, dict) and t.get("task_id"):
            task_map[t["task_id"]] = t

    task_ids = set(task_map.keys())

    dangling: list[str] = []
    for tid, t in task_map.items():
        for dep in t.get("depends_on", []):
            if dep not in task_ids:
                dangling.append(f"{tid}->{dep}")

    if dangling:
        logger.warning(f"[preflight] dangling deps: {dangling}")
        return {
            "valid": False,
            "dangling_deps": dangling,
            "has_cycle": False,
            "cycle_path": [],
            "disconnected": [],
            "execution_waves": [],
            "reason": f"dangling_deps: {dangling}",
        }

    indeg: dict[str, int] = {tid: len(task_map[tid].get("depends_on", [])) for tid in task_ids}
    graph: dict[str, list[str]] = {tid: [] for tid in task_ids}
    for tid, t in task_map.items():
        for dep in t.get("depends_on", []):
            graph[dep].append(tid)

    cycle_path: list[str] = []
    has_cycle = False
    queue: deque[str] = deque([tid for tid, d in indeg.items() if d == 0])
    visited: list[str] = []
    while queue:
        node = queue.popleft()
        visited.append(node)
        for nb in graph[node]:
            indeg[nb] -= 1
            if indeg[nb] == 0:
                queue.append(nb)

    if len(visited) != len(task_ids):
        has_cycle = True
        remaining = task_ids - set(visited)
        cycle_path = list(remaining)
        logger.warning(f"[preflight] cycle detected: {cycle_path}")
        return {
            "valid": False,
            "dangling_deps": [],
            "has_cycle": True,
            "cycle_path": cycle_path,
            "disconnected": [],
            "execution_waves": [],
            "reason": f"cycle: {cycle_path}",
        }

    execution_waves: list[list[str]] = []
    indeg2: dict[str, int] = {tid: len(task_map[tid].get("depends_on", [])) for tid in task_ids}
    remaining = set(task_ids)
    while remaining:
        wave = [tid for tid in remaining if indeg2[tid] == 0]
        if not wave:
            has_cycle = True
            cycle_path = list(remaining)
            break
        execution_waves.append(wave)
        for tid in wave:
            remaining.discard(tid)
            for nb in graph[tid]:
                indeg2[nb] -= 1

    if has_cycle:
        return {
            "valid": False,
            "dangling_deps": [],
            "has_cycle": True,
            "cycle_path": cycle_path,
            "disconnected": [],
            "execution_waves": [],
            "reason": f"cycle during simulation: {cycle_path}",
        }

    depended_on: set[str] = set()
    for tid in task_ids:
        for dep in task_map[tid].get("depends_on", []):
            depended_on.add(dep)
    roots = [tid for tid in task_ids if indeg.get(tid, 0) == 0]
    non_root_not_depended = [
        tid for tid in task_ids
        if tid not in roots and tid not in depended_on
    ]

    disconnected = non_root_not_depended
    if disconnected:
        logger.warning(f"[preflight] disconnected nodes: {disconnected}")

    return {
        "valid": len(disconnected) == 0,
        "dangling_deps": [],
        "has_cycle": False,
        "cycle_path": [],
        "disconnected": disconnected,
        "execution_waves": execution_waves,
        "reason": "" if not disconnected else f"disconnected: {disconnected}",
    }


__all__ = ["preflight_dag_validate"]