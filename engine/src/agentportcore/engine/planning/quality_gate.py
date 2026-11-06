from __future__ import annotations

import logging
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


def quality_gate_check(
    state: dict[str, Any],
    plan: dict[str, Any] | None = None,
    task_results: dict[str, Any] | None = None,
    max_iterations: int = 5,
) -> tuple[bool, list[str]]:
    """质量门禁 — 执行后6维度检查 (实施方案 6.4).

    维度:
      1. dependency_completeness: 所有 depends_on 均有结果
      2. task_count: 任务数 1-20
      3. synthesis_exists: synthesis_task_id 存在且有结果
      4. no_resource_conflict: resource_conflicts 为空
      5. error_rate: 错误率 ≤ 50%
      6. max_iterations: 未超限

    Args:
        state: 当前状态 (含 plan / task_results / resource_conflicts / iteration)
        plan: 可选, 显式 plan (优先于 state["plan"])
        task_results: 可选, 显式 task_results (优先于 state["task_results"])
        max_iterations: 最大迭代次数

    Returns:
        (passed, reasons): 是否通过 + 不通过原因列表
    """
    plan = plan or state.get("plan", {}) or {}
    task_results = task_results or state.get("task_results", {}) or {}
    resource_conflicts = state.get("resource_conflicts", []) or []
    iteration = state.get("iteration", 0)

    reasons: list[str] = []
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []

    if not 1 <= len(tasks) <= 20:
        reasons.append(f"task_count={len(tasks)} 超出 [1,20] 范围")

    task_ids = {t.get("task_id") for t in tasks if isinstance(t, dict)}
    synthesis_id = plan.get("synthesis_task_id") if isinstance(plan, dict) else None
    if synthesis_id and synthesis_id not in task_ids:
        reasons.append(f"synthesis_task_id={synthesis_id} 不在 tasks 中")

    dep_ok = True
    for t in tasks:
        if not isinstance(t, dict):
            continue
        for dep in t.get("depends_on", []):
            if dep not in task_results:
                dep_ok = False
                reasons.append(f"task {t.get('task_id')} 依赖 {dep} 无执行结果")
                break
        if not dep_ok:
            break

    if synthesis_id and synthesis_id not in task_results:
        reasons.append(f"synthesis_task {synthesis_id} 无执行结果")

    if resource_conflicts:
        reasons.append(f"检测到 {len(resource_conflicts)} 个资源冲突")

    if task_results:
        total = len(task_results)
        errors = sum(
            1
            for v in task_results.values()
            if isinstance(v, str) and (v.startswith("[ERROR]") or v.startswith("[SKIPPED]"))
        )
        error_rate = errors / total if total > 0 else 0.0
        if error_rate > 0.5:
            reasons.append(f"错误率 {error_rate:.0%} > 50% ({errors}/{total})")

    if iteration >= max_iterations:
        reasons.append(f"迭代次数 {iteration} 已达上限 {max_iterations}")

    passed = len(reasons) == 0
    if not passed:
        logger.warning(f"[quality_gate] NOT PASSED: {reasons}")
    return passed, reasons


__all__ = ["quality_gate_check"]