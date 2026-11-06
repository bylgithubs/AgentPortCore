from __future__ import annotations

import logging
from collections import deque
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


_preflight_config_cache: dict[str, Any] = {"value": None, "ts": 0.0}
_PREFLIGHT_CONFIG_TTL = 60.0


def _load_preflight_config() -> dict[str, Any]:
    import time as _time

    now = _time.time()
    cached = _preflight_config_cache.get("value")
    if cached is not None and (now - _preflight_config_cache.get("ts", 0)) < _PREFLIGHT_CONFIG_TTL:
        return cached

    cfg: dict[str, Any] = {
        "enabled": True,
        "plan_simulation": True,
        "tool_health_simulation": True,
        "resource_simulation": True,
        "critical_path_identification": True,
        "auto_correction": True,
        "execution_deviation_threshold": 0.05,
        "max_concurrent_per_task": 10,
        "estimated_memory_mb_per_task": 256,
    }
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_key, config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'preflight'"
                )
                for row in cur.fetchall():
                    key, value = row[0], row[1]
                    if isinstance(value, dict):
                        cfg[key] = value
                    else:
                        cfg[key] = value
        finally:
            conn.close()
    except Exception:
        pass

    _preflight_config_cache["value"] = cfg
    _preflight_config_cache["ts"] = now
    return cfg


def preflight_dag_validate(plan: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    """规划前 DAG 预检 — 连通性 + 环检测 + 执行仿真 + 工具健康 + 资源模拟 + 关键路径 + 自动修正.

    检查项:
      1. 无悬空依赖 (depends_on 引用的 task_id 必须存在)
      2. 无循环依赖 (DAG 拓扑排序覆盖所有节点)
      3. 全连通 (从 root 出发可达所有节点, 非 root 节点至少被一个节点依赖)
      4. 可仿真执行 (拓扑排序成功 → 任务批次列表)
      5. 工具健康模拟 (可选)
      6. 资源模拟 (可选)
      7. 关键路径识别 (可选)
      8. 自动修正 (可选, 对不可执行规划自动调整)

    Args:
        plan: {"tasks": [TaskSpec, ...], "synthesis_task_id": "...", ...}
        config: 可选预检配置 (None 则从 PG 加载)

    Returns:
        {
            "valid": bool,
            "dangling_deps": list[str],
            "has_cycle": bool,
            "cycle_path": list[str],
            "disconnected": list[str],
            "execution_waves": list[list[str]],
            "deviation_rate": float,
            "unhealthy_tools": list[str],
            "resource_overload": list[str],
            "critical_path": list[str] | None,
            "auto_corrected": bool,
            "reason": str,
        }
    """
    cfg = config or _load_preflight_config()
    if cfg.get("enabled", True) is False:
        return {"valid": True, "reason": "preflight_disabled"}

    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    if not tasks:
        return {
            "valid": False,
            "dangling_deps": [],
            "has_cycle": False,
            "cycle_path": [],
            "disconnected": [],
            "execution_waves": [],
            "deviation_rate": 0.0,
            "unhealthy_tools": [],
            "resource_overload": [],
            "critical_path": None,
            "auto_corrected": False,
            "reason": "empty_plan",
        }

    task_map: dict[str, dict[str, Any]] = {}
    for t in tasks:
        if isinstance(t, dict) and t.get("task_id"):
            task_map[t["task_id"]] = t

    task_ids = set(task_map.keys())
    ordered_task_ids = list(task_map.keys())

    dangling: list[str] = []
    for tid, t in task_map.items():
        for dep in t.get("depends_on", []):
            if dep not in task_ids:
                dangling.append(f"{tid}->{dep}")

    if dangling:
        logger.warning(f"[preflight] dangling deps: {dangling}")
        if cfg.get("auto_correction", False):
            for tid, t in task_map.items():
                t["depends_on"] = [d for d in (t.get("depends_on") or []) if d in task_ids]
            dangling = []
        else:
            return {
                "valid": False,
                "dangling_deps": dangling,
                "has_cycle": False,
                "cycle_path": [],
                "disconnected": [],
                "execution_waves": [],
                "deviation_rate": 0.0,
                "unhealthy_tools": [],
                "resource_overload": [],
                "critical_path": None,
                "auto_corrected": False,
                "reason": f"dangling_deps: {dangling}",
            }

    indeg: dict[str, int] = {tid: len(task_map[tid].get("depends_on", [])) for tid in ordered_task_ids}
    roots: list[str] = [tid for tid in ordered_task_ids if indeg[tid] == 0]
    graph: dict[str, list[str]] = {tid: [] for tid in ordered_task_ids}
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
        if cfg.get("auto_correction", False):
            for tid in remaining:
                task_map[tid]["depends_on"] = []
            return preflight_dag_validate(plan, config=cfg)
        return {
            "valid": False,
            "dangling_deps": [],
            "has_cycle": True,
            "cycle_path": cycle_path,
            "disconnected": [],
            "execution_waves": [],
            "deviation_rate": 0.0,
            "unhealthy_tools": [],
            "resource_overload": [],
            "critical_path": None,
            "auto_corrected": cfg.get("auto_correction", False),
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
            "deviation_rate": 0.0,
            "unhealthy_tools": [],
            "resource_overload": [],
            "critical_path": None,
            "auto_corrected": False,
            "reason": f"cycle during simulation: {cycle_path}",
        }

    depended_on: set[str] = set()
    for tid in task_ids:
        for dep in task_map[tid].get("depends_on", []):
            depended_on.add(dep)

    undirected: dict[str, set[str]] = {tid: set() for tid in task_ids}
    for tid, t in task_map.items():
        for dep in t.get("depends_on", []):
            if dep in undirected:
                undirected[tid].add(dep)
                undirected[dep].add(tid)
    visited_nodes: set[str] = set()
    if task_ids:
        start = roots[0] if roots else next(iter(task_ids))
        bfs: deque[str] = deque([start])
        visited_nodes.add(start)
        while bfs:
            node = bfs.popleft()
            for nb in undirected[node]:
                if nb not in visited_nodes:
                    visited_nodes.add(nb)
                    bfs.append(nb)
    disconnected = sorted(task_ids - visited_nodes)
    if disconnected:
        logger.warning(f"[preflight] disconnected nodes: {disconnected}")
        if cfg.get("auto_correction", False):
            for tid in disconnected:
                if roots:
                    task_map[tid]["depends_on"] = [roots[0]]
                else:
                    task_map[tid]["depends_on"] = []
            disconnected = []

    deviation_rate = 0.0
    unhealthy_tools: list[str] = []
    resource_overload: list[str] = []
    critical_path: list[str] | None = None

    if cfg.get("plan_simulation", True):
        deviation_rate = _estimate_deviation_rate(task_map, execution_waves)

    if cfg.get("tool_health_simulation", True):
        unhealthy_tools = _simulate_tool_health(task_map)

    if cfg.get("resource_simulation", True):
        max_concurrent = int(cfg.get("max_concurrent_per_task", 10))
        resource_overload = _simulate_resource(task_map, execution_waves, max_concurrent)

    if cfg.get("critical_path_identification", True):
        critical_path = _identify_critical_path(task_map, graph)

    return {
        "valid": len(disconnected) == 0,
        "dangling_deps": [],
        "has_cycle": False,
        "cycle_path": [],
        "disconnected": disconnected,
        "execution_waves": execution_waves,
        "deviation_rate": round(deviation_rate, 4),
        "unhealthy_tools": unhealthy_tools,
        "resource_overload": resource_overload,
        "critical_path": critical_path,
        "auto_corrected": cfg.get("auto_correction", False),
        "reason": "" if not disconnected else f"disconnected: {disconnected}",
    }


def _estimate_deviation_rate(
    task_map: dict[str, dict[str, Any]],
    waves: list[list[str]],
) -> float:
    """估算执行偏差率 — 基于任务数和并行度的简单估算."""
    total = len(task_map)
    if total == 0:
        return 0.0
    max_wave_size = max((len(w) for w in waves), default=1)
    expected_waves = len(waves)
    actual_waves = max(1, (total + max_wave_size - 1) // max_wave_size)
    deviation = abs(expected_waves - actual_waves) / max(expected_waves, 1)
    return min(deviation, 1.0)


def _simulate_tool_health(task_map: dict[str, dict[str, Any]]) -> list[str]:
    """工具健康模拟 — 检查任务涉及的工具是否健康.

    复用 tool_execution.health_check 结果, 不健康工具标记.
    """
    unhealthy: list[str] = []
    tool_names: set[str] = set()
    for t in task_map.values():
        tools = t.get("tools") or t.get("tool_names") or []
        if isinstance(tools, list):
            tool_names.update(str(tl) for tl in tools if tl)

    if not tool_names:
        return unhealthy

    try:
        import asyncio

        from agentportcore.engine.infrastructure.cache.redis_cache import get_redis

        async def _check() -> list[str]:
            client = await get_redis()
            if client is None:
                return []
            bad: list[str] = []
            for tool in tool_names:
                try:
                    health = await client.get(f"tool:health:{tool}")
                except Exception:
                    health = None
                if health == b"false" or health == "false" or health is False:
                    bad.append(tool)
            return bad

        try:
            running_loop = asyncio.get_running_loop()
            if running_loop.is_running():
                unhealthy = []
            else:
                unhealthy = running_loop.run_until_complete(_check())
        except RuntimeError:
            unhealthy = asyncio.run(_check())
    except Exception:
        pass

    return unhealthy


def _simulate_resource(
    task_map: dict[str, dict[str, Any]],
    waves: list[list[str]],
    max_concurrent: int,
) -> list[str]:
    """资源模拟 — 检查并发占用是否超限."""
    overload: list[str] = []
    for wave in waves:
        if len(wave) > max_concurrent:
            overload.append(f"wave_concurrent={len(wave)} > max={max_concurrent}")
    return overload


def _identify_critical_path(
    task_map: dict[str, dict[str, Any]],
    graph: dict[str, list[str]],
) -> list[str]:
    """关键路径识别 — DAG 最长依赖链."""
    memo: dict[str, int] = {}

    def _depth(tid: str) -> int:
        if tid in memo:
            return memo[tid]
        deps = task_map.get(tid, {}).get("depends_on", []) or []
        if not deps:
            memo[tid] = 1
            return 1
        max_dep_depth = max((_depth(d) for d in deps if d in task_map), default=0)
        memo[tid] = max_dep_depth + 1
        return memo[tid]

    for tid in task_map:
        _depth(tid)

    if not memo:
        return []

    end_tid = max(memo, key=memo.get)
    path: list[str] = []
    current = end_tid
    while current:
        path.append(current)
        deps = task_map.get(current, {}).get("depends_on", []) or []
        valid_deps = [d for d in deps if d in task_map]
        if not valid_deps:
            break
        current = max(valid_deps, key=lambda d: memo.get(d, 0))
    path.reverse()
    return path


__all__ = ["preflight_dag_validate"]
