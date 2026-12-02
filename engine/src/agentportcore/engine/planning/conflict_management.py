"""冲突管理 — 4类冲突检测 + 4种差异化消解策略 (实施方案 conflict_management).

冲突类型:
  - circular_dependency: 循环依赖
  - resource_contention: 资源争用 (写写/读写冲突)
  - goal_conflict: 目标冲突 (任务目标互斥)
  - data_conflict: 数据冲突 (字段级一致性/schema不匹配)

消解策略 (降级链):
  1. replan: 重新规划
  2. serialize: 串行化执行
  3. arbitrate: 优先级仲裁
  4. negotiate: 协商 (跨Agent交叉验证)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class Conflict:
    conflict_type: str
    description: str
    involved_tasks: list[str] = field(default_factory=list)
    severity: str = "medium"


@dataclass
class ConflictResolution:
    strategy: str
    resolved: bool
    detail: str = ""


class ConflictManager:
    """4类冲突管理器."""

    RESOLUTION_FALLBACK_CHAIN = ["replan", "serialize", "arbitrate", "negotiate"]

    def __init__(self, arbitration_priority: dict[str, int] | None = None) -> None:
        self._arbitration_priority = arbitration_priority or {}

    @staticmethod
    def _task_id(t: dict[str, Any]) -> str:
        return str(t.get("task_id") or t.get("id") or "")

    @staticmethod
    def _task_deps(t: dict[str, Any]) -> list[str]:
        deps = t.get("requires")
        if deps is None:
            deps = t.get("depends_on")
        return [str(d) for d in (deps or [])]

    def detect_all(self, plan: dict[str, Any]) -> list[Conflict]:
        """检测所有4类冲突."""
        conflicts: list[Conflict] = []
        conflicts.extend(self._detect_circular_dependency(plan))
        conflicts.extend(self._detect_resource_contention(plan))
        conflicts.extend(self._detect_goal_conflict(plan))
        conflicts.extend(self._detect_data_conflict(plan))
        return conflicts

    def resolve(self, conflict: Conflict) -> ConflictResolution:
        """按降级链选择消解策略."""
        for strategy in self.RESOLUTION_FALLBACK_CHAIN:
            if strategy == "replan" and conflict.conflict_type in ("circular_dependency", "goal_conflict"):
                return ConflictResolution("replan", True, "replan to fix structural conflict")
            if strategy == "serialize" and conflict.conflict_type == "resource_contention":
                return ConflictResolution("serialize", True, "serialize conflicting tasks")
            if strategy == "arbitrate":
                winner = self._arbitrate(conflict)
                if winner:
                    return ConflictResolution("arbitrate", True, f"arbitrated winner={winner}")
            if strategy == "negotiate" and conflict.conflict_type == "data_conflict":
                return ConflictResolution("negotiate", True, "cross-agent validation needed")
        return ConflictResolution("escalate", False, "no resolution strategy applicable, escalate")

    def _detect_circular_dependency(self, plan: dict[str, Any]) -> list[Conflict]:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        graph: dict[str, list[str]] = {}
        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = self._task_id(t)
            graph[tid] = self._task_deps(t)

        cycles: list[list[str]] = []
        visited: set[str] = set()
        stack: list[str] = []

        def _dfs(node: str) -> None:
            if node in stack:
                idx = stack.index(node)
                cycles.append([*stack[idx:], node])
                return
            if node in visited:
                return
            visited.add(node)
            stack.append(node)
            for dep in graph.get(node, []):
                _dfs(dep)
            stack.pop()

        for node in graph:
            _dfs(node)

        conflicts = []
        for cycle in cycles:
            conflicts.append(Conflict(
                conflict_type="circular_dependency",
                description=f"circular dependency: {' -> '.join(cycle)}",
                involved_tasks=list(set(cycle)),
                severity="high",
            ))
        return conflicts

    def _detect_resource_contention(self, plan: dict[str, Any]) -> list[Conflict]:
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        raw = detect_resource_conflicts(plan)
        conflicts = []
        for r in raw:
            conflicts.append(Conflict(
                conflict_type="resource_contention",
                description=str(r),
                involved_tasks=[r.get("task_a", ""), r.get("task_b", "")] if isinstance(r, dict) else [],
                severity="medium",
            ))
        return conflicts

    def _detect_goal_conflict(self, plan: dict[str, Any]) -> list[Conflict]:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        conflicts = []
        goal_keywords = {"delete", "remove", "drop", "create", "insert", "update"}
        for i, t1 in enumerate(tasks):
            if not isinstance(t1, dict):
                continue
            tid1 = self._task_id(t1)
            desc1 = str(t1.get("description", "")).lower()
            goals1 = {k for k in goal_keywords if k in desc1}
            if not goals1:
                continue
            for j, t2 in enumerate(tasks):
                if j <= i or not isinstance(t2, dict):
                    continue
                tid2 = self._task_id(t2)
                desc2 = str(t2.get("description", "")).lower()
                if ("delete" in goals1 and "create" in desc2) or ("drop" in goals1 and "create" in desc2):
                    conflicts.append(Conflict(
                        conflict_type="goal_conflict",
                        description=f"task '{tid1}' and '{tid2}' have conflicting goals",
                        involved_tasks=[tid1, tid2],
                        severity="high",
                    ))
        return conflicts

    def _detect_data_conflict(self, plan: dict[str, Any]) -> list[Conflict]:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        conflicts = []
        for i, t1 in enumerate(tasks):
            if not isinstance(t1, dict):
                continue
            tid1 = self._task_id(t1)
            outs1 = t1.get("outputs") or ([t1.get("output")] if t1.get("output") else [])
            if not outs1:
                continue
            for j, t2 in enumerate(tasks):
                if j <= i or not isinstance(t2, dict):
                    continue
                tid2 = self._task_id(t2)
                outs2 = t2.get("outputs") or ([t2.get("output")] if t2.get("output") else [])
                common = set(map(str, outs1)) & set(map(str, outs2))
                deps2 = self._task_deps(t2)
                if common and tid1 not in deps2:
                    conflicts.append(Conflict(
                        conflict_type="data_conflict",
                        description=f"tasks '{tid1}' and '{tid2}' produce overlapping outputs without dependency: {common}",
                        involved_tasks=[tid1, tid2],
                        severity="medium",
                    ))
        return conflicts

    def _arbitrate(self, conflict: Conflict) -> str | None:
        if not conflict.involved_tasks:
            return None
        return max(
            conflict.involved_tasks,
            key=lambda t: self._arbitration_priority.get(t, 0),
        )


_manager_instance: ConflictManager | None = None


def get_conflict_manager() -> ConflictManager:
    global _manager_instance
    if _manager_instance is None:
        _manager_instance = ConflictManager()
    return _manager_instance


__all__ = ["Conflict", "ConflictManager", "ConflictResolution", "get_conflict_manager"]
