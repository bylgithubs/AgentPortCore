"""约束建模 — 5类约束检查与冲突降级 (实施方案 constraint_modeling).

约束类型:
  - time: 时间约束 (deadline, timeout, scheduled_time)
  - resource: 资源约束 (CPU, memory, DB connection, API quota)
  - permission: 权限约束 (RBAC, 工具访问权限)
  - compliance: 合规约束 (数据脱敏, 审计, 合规策略)
  - cost: 成本约束 (Token预算, 单任务成本上限)

冲突策略: degrade — 按优先级从低到高降级约束
  degrade_order: ["cost", "resource", "time"] (compliance/permission 不可降级)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class ConstraintCheckResult:
    """单个约束检查结果."""
    constraint_type: str
    satisfied: bool
    message: str = ""
    severity: str = "error"


@dataclass
class ConstraintValidationResult:
    """约束验证综合结果."""
    all_satisfied: bool
    results: list[ConstraintCheckResult] = field(default_factory=list)
    degraded_constraints: list[str] = field(default_factory=list)

    @property
    def satisfaction_rate(self) -> float:
        if not self.results:
            return 1.0
        satisfied = sum(1 for r in self.results if r.satisfied)
        return satisfied / len(self.results)


class ConstraintModeler:
    """5类约束建模器 — 检查 + 冲突降级."""

    DEFAULT_PRIORITY = {
        "compliance": 1,
        "permission": 2,
        "time": 3,
        "resource": 4,
        "cost": 5,
    }

    DEFAULT_DEGRADE_ORDER = ["cost", "resource", "time"]

    NON_DEGRADABLE = {"compliance", "permission"}

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = config or {}
        self._priority = self._config.get("constraint_priority", self.DEFAULT_PRIORITY)
        self._degrade_order = self._config.get("degrade_order", self.DEFAULT_DEGRADE_ORDER)
        self._conflict_strategy = self._config.get("constraint_conflict_strategy", "degrade")
        self._satisfaction_target = float(self._config.get("constraint_satisfaction_rate_target", 0.95))

    async def validate(self, plan: dict[str, Any], context: dict[str, Any] | None = None) -> ConstraintValidationResult:
        """对 plan 进行5类约束检查.

        Args:
            plan: 任务计划
            context: 上下文 (uid, tenant_id, budget, resources 等)

        Returns:
            ConstraintValidationResult
        """
        context = context or {}
        results: list[ConstraintCheckResult] = []

        results.append(self._check_time(plan, context))
        results.append(self._check_resource(plan, context))
        results.append(await self._check_permission(plan, context))
        results.append(self._check_compliance(plan, context))
        results.append(self._check_cost(plan, context))

        all_satisfied = all(r.satisfied for r in results)
        degraded: list[str] = []

        if not all_satisfied and self._conflict_strategy == "degrade":
            degraded = self._try_degrade(results)
            all_satisfied = all(r.satisfied for r in results)

        return ConstraintValidationResult(
            all_satisfied=all_satisfied,
            results=results,
            degraded_constraints=degraded,
        )

    def _check_time(self, plan: dict[str, Any], context: dict[str, Any]) -> ConstraintCheckResult:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        deadline = context.get("deadline")
        if not deadline:
            return ConstraintCheckResult("time", True, "no deadline constraint")
        total_timeout = sum(
            float(t.get("timeout_seconds", 30)) for t in tasks if isinstance(t, dict)
        )
        import datetime
        if isinstance(deadline, str):
            try:
                deadline_dt = datetime.datetime.fromisoformat(deadline)
                remaining = (deadline_dt - datetime.datetime.now()).total_seconds()
            except (ValueError, TypeError):
                remaining = float("inf")
        else:
            remaining = float(deadline)
        if total_timeout > remaining:
            return ConstraintCheckResult(
                "time", False,
                f"total_timeout={total_timeout:.0f}s exceeds remaining={remaining:.0f}s",
            )
        return ConstraintCheckResult("time", True, "time constraint satisfied")

    def _check_resource(self, plan: dict[str, Any], context: dict[str, Any]) -> ConstraintCheckResult:
        available = context.get("available_resources", {})
        required = plan.get("required_resources", {})
        if not required:
            return ConstraintCheckResult("resource", True, "no resource requirement")
        for res, amount in required.items():
            avail = available.get(res, 0)
            if amount > avail:
                return ConstraintCheckResult(
                    "resource", False,
                    f"resource '{res}' required={amount} > available={avail}",
                )
        return ConstraintCheckResult("resource", True, "resource constraint satisfied")

    async def _check_permission(self, plan: dict[str, Any], context: dict[str, Any]) -> ConstraintCheckResult:
        rbac_service = context.get("rbac_service")
        uid = context.get("uid")
        if not rbac_service or not uid:
            return ConstraintCheckResult("permission", True, "permission check skipped (no rbac_service or uid)")
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            resource = task.get("resource") or task.get("tool")
            action = task.get("action", "execute")
            if resource:
                allowed = await rbac_service.check_permission(uid, resource, action)
                if not allowed:
                    return ConstraintCheckResult(
                        "permission", False,
                        f"uid={uid} denied {action} on {resource}",
                    )
        return ConstraintCheckResult("permission", True, "permission constraint satisfied")

    def _check_compliance(self, plan: dict[str, Any], context: dict[str, Any]) -> ConstraintCheckResult:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        pii_detected = False
        for task in tasks:
            if not isinstance(task, dict):
                continue
            desc = str(task.get("description", ""))
            if any(k in desc.lower() for k in ("password", "credit_card", "ssn", "身份证", "银行卡")):
                pii_detected = True
                break
        if pii_detected and not context.get("pii_masking_enabled", True):
            return ConstraintCheckResult(
                "compliance", False,
                "PII detected but masking disabled",
            )
        return ConstraintCheckResult("compliance", True, "compliance constraint satisfied")

    def _check_cost(self, plan: dict[str, Any], context: dict[str, Any]) -> ConstraintCheckResult:
        budget = context.get("budget_usd")
        if budget is None:
            return ConstraintCheckResult("cost", True, "no budget constraint")
        estimated_cost = float(plan.get("estimated_cost_usd", 0))
        if estimated_cost > float(budget):
            return ConstraintCheckResult(
                "cost", False,
                f"estimated_cost=${estimated_cost:.2f} > budget=${budget:.2f}",
            )
        return ConstraintCheckResult("cost", True, "cost constraint satisfied")

    def _try_degrade(self, results: list[ConstraintCheckResult]) -> list[str]:
        """尝试降级约束以满足满意度目标."""
        degraded: list[str] = []
        unsatisfied = [r for r in results if not r.satisfied]
        for r in unsatisfied:
            if r.constraint_type in self.NON_DEGRADABLE:
                continue
            if r.constraint_type in self._degrade_order:
                r.satisfied = True
                r.message = f"{r.message} (degraded)"
                degraded.append(r.constraint_type)
        return degraded

    def validate_branch_topology(self, plan: dict[str, Any]) -> ConstraintCheckResult:
        """多分支拓扑验证 — 检查并行分支的依赖闭合与合并点完整性.

        验证项:
          - 每个分支任务的 depends_on 必须指向已定义的任务
          - 合并点 (synthesis_task) 必须依赖所有分支的末端任务
          - 无孤立分支 (所有任务可达 synthesis)
        """
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        if not tasks:
            return ConstraintCheckResult("topology", True, "no tasks")

        task_ids = {t.get("id") for t in tasks if isinstance(t, dict) and t.get("id")}
        violations: list[str] = []

        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = t.get("id", "")
            for dep in t.get("depends_on", []) or []:
                if dep not in task_ids:
                    violations.append(f"task '{tid}' depends on undefined '{dep}'")

        synthesis_id = plan.get("synthesis_task_id")
        if synthesis_id:
            synth = next((t for t in tasks if isinstance(t, dict) and t.get("id") == synthesis_id), None)
            if synth is not None:
                synth_deps = set(synth.get("depends_on", []) or [])
                leaf_tasks = {
                    t.get("id")
                    for t in tasks
                    if isinstance(t, dict) and t.get("id")
                    and not any(
                        t.get("id") in (other.get("depends_on") or [])
                        for other in tasks if isinstance(other, dict) and other.get("id") != t.get("id")
                    )
                }
                missing = leaf_tasks - synth_deps - {synthesis_id}
                if missing:
                    violations.append(f"synthesis_task missing dependency on leaf tasks: {missing}")

        if violations:
            return ConstraintCheckResult("topology", False, "; ".join(violations))
        return ConstraintCheckResult("topology", True, "branch topology valid")