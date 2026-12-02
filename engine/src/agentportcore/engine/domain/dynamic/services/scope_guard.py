"""Phase 1 (Workflow-Led): ScopeGuard — 作用域硬隔离校验器.

隔离规则 (确定性外壳包裹自主内核):
  - outer scope 只能包含: PLAN / SECURITY_GATE / APPROVAL / EXECUTE / SLA / CLOSURE / START / END / SUBFLOW
  - kernel scope 只能包含: AGENT / CODE / CONDITION / PARALLEL / LOOP
  - outer 节点不得直接依赖 kernel 节点 (kernel 产出仅由 PLAN 节点统一映射回 outer)
  - 跨 scope 引用一律拒绝 (ScopeViolationError)
  - guardian 节点必须为 outer scope 且不可被 kernel 节点引用

Replan 风险复核:
  - Replanner 生成的 Patch 在应用前必须通过 ScopeGuard.review_patch()
  - 任何引入跨 scope 依赖 / 将 kernel 节点标记为 guardian 的 Patch 一律拒绝
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
    from agentportcore.engine.domain.entities.flow import FlowNodeType

OUTER_ALLOWED_TYPES: set[str] = {
    "start",
    "end",
    "plan",
    "security_gate",
    "approval",
    "execute",
    "sla",
    "closure",
    "subflow",
}

KERNEL_ALLOWED_TYPES: set[str] = {
    "agent",
    "code",
    "condition",
    "parallel",
    "loop",
}


class ScopeViolationError(Exception):
    """作用域隔离违规 — 必须阻断执行/编译."""


@dataclass
class ScopeReviewResult:
    passed: bool
    violations: list[str]

    @property
    def error_message(self) -> str:
        return "; ".join(self.violations)


class ScopeGuard:
    """作用域隔离硬校验.

    所有校验方法都是纯函数式 (不 mutate 输入), 返回 ScopeReviewResult.
    """

    def __init__(self) -> None:
        self._outer_allowed = OUTER_ALLOWED_TYPES
        self._kernel_allowed = KERNEL_ALLOWED_TYPES
        self._high_risk_keywords = (
            "delete", "drop", "truncate", "rm -rf", "format",
            "deploy", "release", "publish", "migrate",
            "money", "payment", "transfer", "refund",
            "password", "secret", "api_key", "token",
        )

    def _assess_node_risk(self, node: Any) -> str:
        text = f"{getattr(node, 'description', '')} {getattr(node, 'task_description', '')} {getattr(node, 'agent_slug', '')}".lower()
        for kw in self._high_risk_keywords:
            if kw in text:
                if kw in ("rm -rf", "drop", "truncate", "format"):
                    return "CRITICAL"
                return "HIGH"
        return "LOW"

    def review_replan_risk(
        self,
        original_plan: DagPlan,
        new_plan: DagPlan,
        approved_risk_level: str = "LOW",
    ) -> ScopeReviewResult:
        """重规划风险复审 (验收标准 15).

        重规划引入原计划未审批的 HIGH/CRITICAL 节点时，拦截并上交人工审批.
        复审记录写入 AuditLogger.
        """
        violations: list[str] = []
        original_ids = {n.node_id for n in original_plan.nodes}

        for node in new_plan.nodes:
            if node.node_id in original_ids:
                continue
            risk = self._assess_node_risk(node)
            if risk in ("HIGH", "CRITICAL") and risk != approved_risk_level:
                violations.append(
                    f"重规划引入未审批的 {risk} 风险节点 '{node.node_id}'"
                    f" (agent={getattr(node, 'agent_slug', '')}) — 需人工复审"
                )

        try:
            from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger

            audit_logger.log(
                actor_id="system",
                action="replan_risk_review",
                resource_type="dag_plan",
                resource_id=getattr(new_plan, "plan_id", "unknown"),
                metadata={
                    "passed": len(violations) == 0,
                    "violations": violations,
                    "original_node_count": len(original_plan.nodes),
                    "new_node_count": len(new_plan.nodes),
                },
            )
        except Exception as exc:
            logger.debug(f"[ScopeGuard] audit log failed: {exc}")

        return ScopeReviewResult(passed=len(violations) == 0, violations=violations)

    def validate_replan(
        self,
        old_plan: DagPlan,
        new_plan: DagPlan,
    ) -> ScopeReviewResult:
        """重规划作用域校验 (验收标准 1).

        对比新旧 DagPlan, 确保 scope='outer' 的骨架节点不可被删除、修改或改变依赖.
        校验范围: 主 DagPlan 顶层节点 (SubflowNode 引用的子流程骨架由 FlowDefinition 自身校验).
        """
        violations: list[str] = []
        old_map = {n.node_id: n for n in old_plan.nodes}
        new_map = {n.node_id: n for n in new_plan.nodes}

        for nid, old_node in old_map.items():
            if getattr(old_node, "scope", "kernel") != "outer":
                continue

            if nid not in new_map:
                violations.append(f"重规划试图删除外层节点 '{nid}'")
                continue

            new_node = new_map[nid]
            old_slug = getattr(old_node, "agent_slug", None)
            new_slug = getattr(new_node, "agent_slug", None)
            if new_slug != old_slug:
                violations.append(
                    f"重规划试图修改外层节点 '{nid}' 的 agent_slug: "
                    f"{old_slug} -> {new_slug}"
                )

            old_deps = list(getattr(old_node, "depends_on", []) or [])
            new_deps = list(getattr(new_node, "depends_on", []) or [])
            if new_deps != old_deps:
                violations.append(
                    f"重规划试图修改外层节点 '{nid}' 的 depends_on: "
                    f"{old_deps} -> {new_deps}"
                )

        try:
            from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger

            audit_logger.log(
                actor_id="system",
                action="replan_scope_validate",
                resource_type="dag_plan",
                resource_id=getattr(new_plan, "plan_id", "unknown"),
                metadata={
                    "passed": len(violations) == 0,
                    "violations": violations,
                },
                is_security_event=len(violations) > 0,
            )
        except Exception as exc:
            logger.debug(f"[ScopeGuard] audit log failed: {exc}")

        return ScopeReviewResult(passed=len(violations) == 0, violations=violations)

    def validate_plan(self, dag_plan: DagPlan) -> ScopeReviewResult:
        """校验 DagPlan 内所有节点的 scope 与跨 scope 依赖."""
        violations: list[str] = []
        node_map = {n.node_id: n for n in dag_plan.nodes}

        for node in dag_plan.nodes:
            scope = getattr(node, "scope", "kernel")
            ntype = str(getattr(node, "node_type", "agent"))
            is_guardian = bool(getattr(node, "is_guardian", False))

            if scope == "outer":
                if ntype not in self._outer_allowed:
                    violations.append(
                        f"outer scope 节点 '{node.node_id}' 类型 '{ntype}' 不被允许 "
                        f"(允许: {sorted(self._outer_allowed)})"
                    )
                if ntype == "agent" and not is_guardian:
                    violations.append(
                        f"outer scope AGENT 节点 '{node.node_id}' 必须为 guardian"
                    )
            else:
                if ntype not in self._kernel_allowed:
                    violations.append(
                        f"kernel scope 节点 '{node.node_id}' 类型 '{ntype}' 不被允许 "
                        f"(允许: {sorted(self._kernel_allowed)})"
                    )
                if is_guardian:
                    violations.append(
                        f"kernel scope 节点 '{node.node_id}' 不得标记为 guardian"
                    )

            for dep in getattr(node, "depends_on", []) or []:
                dep_node = node_map.get(dep)
                if dep_node is None:
                    continue
                dep_scope = getattr(dep_node, "scope", "kernel")
                if dep_scope != scope:
                    violations.append(
                        f"节点 '{node.node_id}'({scope}) 跨 scope 依赖 '{dep}'({dep_scope})"
                    )

        return ScopeReviewResult(passed=len(violations) == 0, violations=violations)

    def enforce(self, dag_plan: DagPlan) -> None:
        """强校验: 违规则抛出 ScopeViolationError."""
        result = self.validate_plan(dag_plan)
        if not result.passed:
            raise ScopeViolationError(result.error_message)

    def review_patch(self, patch: Any, base_plan: DagPlan) -> ScopeReviewResult:
        """复核 Replanner Patch 的作用域合规性.

        检查:
          - added_nodes 的 scope/type 合法
          - added_edges 不引入跨 scope 依赖
          - modified_nodes 不把 kernel 节点改为 guardian
        """
        violations: list[str] = []
        base_map = {n.node_id: n for n in base_plan.nodes}
        merged_scope: dict[str, str] = {
            nid: getattr(n, "scope", "kernel") for nid, n in base_map.items()
        }
        merged_type: dict[str, str] = {
            nid: str(getattr(n, "node_type", "agent")) for nid, n in base_map.items()
        }

        for node in getattr(patch, "added_nodes", []) or []:
            nid = getattr(node, "node_id", None)
            if nid is None:
                continue
            scope = getattr(node, "scope", "kernel")
            ntype = str(getattr(node, "node_type", "agent"))
            merged_scope[nid] = scope
            merged_type[nid] = ntype
            allowed = self._outer_allowed if scope == "outer" else self._kernel_allowed
            if ntype not in allowed:
                violations.append(
                    f"Patch 新增节点 '{nid}' scope={scope} 类型 '{ntype}' 不合法"
                )
            if bool(getattr(node, "is_guardian", False)) and scope != "outer":
                violations.append(f"Patch 新增节点 '{nid}' 为 guardian 但 scope={scope}")

        for mod in (getattr(patch, "modified_nodes", {}) or {}).values():
            nid = getattr(mod, "node_id", None)
            if nid is None:
                continue
            if getattr(mod, "scope", None) is not None:
                merged_scope[nid] = mod.scope
            if getattr(mod, "is_guardian", None) is not None:
                if mod.is_guardian and merged_scope.get(nid, "kernel") != "outer":
                    violations.append(
                        f"Patch 修改节点 '{nid}' 为 guardian 但 scope={merged_scope.get(nid)}"
                    )

        for from_id, to_id in getattr(patch, "added_edges", []) or []:
            from_scope = merged_scope.get(from_id, "kernel")
            to_scope = merged_scope.get(to_id, "kernel")
            if from_scope != to_scope:
                violations.append(
                    f"Patch 新增跨 scope 边 '{from_id}'({from_scope}) -> '{to_id}'({to_scope})"
                )

        return ScopeReviewResult(passed=len(violations) == 0, violations=violations)

    @staticmethod
    def filter_state_for_scope(state: dict[str, Any], scope: str) -> dict[str, Any]:
        """根据节点 scope 过滤可访问的 state (验收标准 11).

        - kernel scope: 只能看到 state.kernel.* 字段
        - outer scope: 只能看到 state.outer.* 字段
        """
        if scope == "kernel":
            return {k: v for k, v in state.items() if k.startswith("kernel.") or k == "kernel"}
        if scope == "outer":
            return {k: v for k, v in state.items() if k.startswith("outer.") or k == "outer"}
        return state

    @staticmethod
    def write_to_scope(state: dict[str, Any], scope: str, key: str, value: Any) -> None:
        """将值写入指定 scope 的命名空间.

        内核节点写入 state.kernel.<key>，外壳节点写入 state.outer.<key>.
        """
        namespaced_key = f"{scope}.{key}" if not key.startswith(f"{scope}.") else key
        state[namespaced_key] = value


scope_guard = ScopeGuard()
