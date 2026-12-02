"""任务拆解控制 — 单任务≤max_atomic_actions + 隐式依赖识别 + 边界无重叠.

实施方案 task_decomposition 配置:
  max_atomic_actions_per_task: 3
  implicit_dependency_detection: true
  boundary_clarity_check: true
  overlap_detection: true
  hierarchical_convergence.max_expansion_per_level: 4
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class DecompositionValidationResult:
    valid: bool
    violations: list[str] = field(default_factory=list)
    implicit_dependencies: list[dict[str, Any]] = field(default_factory=list)
    overlaps: list[dict[str, Any]] = field(default_factory=list)


class TaskDecomposer:
    """任务拆解控制器."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = config or {}
        self._max_atomic = int(self._config.get("max_atomic_actions_per_task", 3))
        self._implicit_dep_enabled = bool(self._config.get("implicit_dependency_detection", True))
        self._boundary_check = bool(self._config.get("boundary_clarity_check", True))
        self._overlap_detection = bool(self._config.get("overlap_detection", True))
        self._max_expansion = int(
            self._config.get("hierarchical_convergence", {}).get("max_expansion_per_level", 4)
        )

    @staticmethod
    def _task_id(t: dict[str, Any]) -> str:
        return str(t.get("task_id") or t.get("id") or "")

    @staticmethod
    def _task_deps(t: dict[str, Any]) -> list[str]:
        deps = t.get("requires")
        if deps is None:
            deps = t.get("depends_on")
        return [str(d) for d in (deps or [])]

    def validate(self, plan: dict[str, Any]) -> DecompositionValidationResult:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        violations: list[str] = []

        for task in tasks:
            if not isinstance(task, dict):
                continue
            tid = self._task_id(task)
            actions = task.get("atomic_actions") or task.get("sub_actions") or []
            if len(actions) > self._max_atomic:
                violations.append(
                    f"task '{tid}' has {len(actions)} atomic actions > max {self._max_atomic}"
                )

            if self._boundary_check:
                desc = str(task.get("description", ""))
                if not desc or len(desc.strip()) < 3:
                    violations.append(
                        f"task '{tid}' boundary unclear: empty description"
                    )

        implicit_deps: list[dict[str, Any]] = []
        if self._implicit_dep_enabled:
            implicit_deps = self._detect_implicit_dependencies(tasks)

        overlaps: list[dict[str, Any]] = []
        if self._overlap_detection:
            overlaps = self._detect_overlaps(tasks)

        return DecompositionValidationResult(
            valid=len(violations) == 0,
            violations=violations,
            implicit_dependencies=implicit_deps,
            overlaps=overlaps,
        )

    def _detect_implicit_dependencies(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """识别隐式依赖 — 任务A的输出被任务B使用但未显式声明."""
        deps: list[dict[str, Any]] = []
        task_outputs: dict[str, list[str]] = {}
        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = self._task_id(t)
            outputs = t.get("outputs") or [t.get("output")] if t.get("outputs") or t.get("output") else []
            task_outputs[tid] = [str(o) for o in outputs if o]

        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = self._task_id(t)
            inputs = t.get("inputs") or [t.get("input")] if t.get("inputs") or t.get("input") else []
            explicit_deps = set(self._task_deps(t))
            for inp in inputs:
                inp_str = str(inp)
                for other_tid, outputs in task_outputs.items():
                    if other_tid == tid:
                        continue
                    if any(out in inp_str or inp_str in out for out in outputs):
                        if other_tid not in explicit_deps:
                            deps.append({"from": other_tid, "to": tid, "reason": f"input '{inp_str}' matches output"})
        return deps

    def _detect_overlaps(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """检测任务边界重叠 — 两个任务操作相同资源但无依赖关系."""
        overlaps: list[dict[str, Any]] = []
        for i, t1 in enumerate(tasks):
            if not isinstance(t1, dict):
                continue
            tid1 = self._task_id(t1)
            resources1 = set(t1.get("resources", []) or [])
            for j, t2 in enumerate(tasks):
                if j <= i or not isinstance(t2, dict):
                    continue
                tid2 = self._task_id(t2)
                resources2 = set(t2.get("resources", []) or [])
                common = resources1 & resources2
                if common:
                    t1_deps = set(self._task_deps(t1))
                    t2_deps = set(self._task_deps(t2))
                    if tid1 not in t2_deps and tid2 not in t1_deps:
                        overlaps.append({
                            "task_a": tid1,
                            "task_b": tid2,
                            "shared_resources": list(common),
                        })
        return overlaps


@dataclass
class ChainSegment:
    """长链路分段."""
    segment_id: int
    task_ids: list[str]
    checkpoint_hint: str


class LongChainSegmenter:
    """长链路分段执行 (实施方案 long_chain_segmentation).

    按 max_steps_per_segment 将深度依赖链切分为多段:
      - 每段执行后 checkpoint
      - 每段有独立质量门禁 (fail_fast)
      - 失败时只重规划当前段, 不影响已完成段
    """

    def __init__(self, max_steps_per_segment: int = 4) -> None:
        self.max_steps = max_steps_per_segment

    def segment(self, plan: dict[str, Any]) -> list[ChainSegment]:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        if not tasks:
            return []

        task_map: dict[str, dict[str, Any]] = {}
        in_degree: dict[str, int] = {}
        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = t.get("task_id") or t.get("id")
            if not tid:
                continue
            task_map[str(tid)] = t
            deps = t.get("requires")
            if deps is None:
                deps = t.get("depends_on")
            in_degree[str(tid)] = len(deps or [])

        segments: list[ChainSegment] = []
        current: list[str] = []
        visited: set[str] = set()

        def _all_deps_done(tid: str) -> bool:
            t = task_map.get(tid)
            if not t:
                return True
            deps = t.get("requires")
            if deps is None:
                deps = t.get("depends_on")
            return all(str(dep) in visited for dep in (deps or []))

        remaining = set(task_map.keys())
        while remaining:
            ready = sorted(
                [tid for tid in remaining if _all_deps_done(tid)],
                key=lambda x: (in_degree.get(x, 0), x),
            )
            if not ready:
                ready = sorted(remaining)
            for tid in ready:
                if len(current) >= self.max_steps:
                    segments.append(self._make_segment(len(segments), current))
                    current = []
                current.append(tid)
                visited.add(tid)
                remaining.discard(tid)

        if current:
            segments.append(self._make_segment(len(segments), current))

        return segments

    def _make_segment(self, idx: int, task_ids: list[str]) -> ChainSegment:
        return ChainSegment(
            segment_id=idx,
            task_ids=task_ids,
            checkpoint_hint=f"segment_{idx}_checkpoint",
        )


class DataFlowValidator:
    """子任务数据流验证 — 上游输出覆盖下游输入 (实施方案 data_flow_validation)."""

    def validate(self, plan: dict[str, Any]) -> tuple[bool, list[str]]:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        task_map: dict[str, dict[str, Any]] = {}
        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = t.get("task_id") or t.get("id")
            if tid:
                task_map[str(tid)] = t
        issues: list[str] = []

        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = str(t.get("task_id") or t.get("id") or "")
            inputs = t.get("inputs") or ([t.get("input")] if t.get("input") else [])
            if not inputs:
                continue
            upstream_outputs: set[str] = set()
            deps = t.get("requires")
            if deps is None:
                deps = t.get("depends_on")
            for dep_id in (deps or []):
                dep = task_map.get(str(dep_id))
                if dep:
                    outs = dep.get("outputs") or ([dep.get("output")] if dep.get("output") else [])
                    upstream_outputs.update(str(o) for o in outs if o)
            for inp in inputs:
                inp_str = str(inp)
                if upstream_outputs and not any(o in inp_str or inp_str in o for o in upstream_outputs):
                    issues.append(f"task '{tid}' input '{inp_str}' not covered by upstream outputs")

        return len(issues) == 0, issues


class BoundaryCoverageChecker:
    """边界覆盖率校验 — 任务拆解无遗漏 (实施方案 boundary_coverage_check, 目标≥98%)."""

    def check(self, plan: dict[str, Any], expected_scope: list[str] | None = None) -> tuple[float, list[str]]:
        """返回 (coverage_rate, missing_items)."""
        if not expected_scope:
            return 1.0, []
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        covered: set[str] = set()
        for t in tasks:
            if not isinstance(t, dict):
                continue
            desc = str(t.get("description", ""))
            for scope in expected_scope:
                if scope.lower() in desc.lower():
                    covered.add(scope)
        missing = [s for s in expected_scope if s not in covered]
        coverage = (len(covered) / len(expected_scope)) if expected_scope else 1.0
        return coverage, missing
