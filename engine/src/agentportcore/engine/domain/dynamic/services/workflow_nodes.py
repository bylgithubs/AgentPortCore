"""Phase 2 (Workflow-Led): 主 Workflow 外壳节点处理器.

包含:
  - security_gate_node: 风险分级 (仅判风险, 不做 interrupt)
  - approval_node: 人工审批闭环 (LOW 自动通过 / MEDIUM 通知 / HIGH+ 阻塞)
  - closure_node: 合规闭环 (审计/脱敏/资源释放/合规校验)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from loguru import logger

RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

RISK_LEVELS: list[RiskLevel] = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def _risk_rank(level: str) -> int:
    try:
        return RISK_LEVELS.index(level)  # type: ignore[arg-type]
    except ValueError:
        return len(RISK_LEVELS)


@dataclass
class RiskAssessment:
    node_id: str
    risk_level: RiskLevel
    reasons: list[str] = field(default_factory=list)


@dataclass
class SecurityGateResult:
    risk_level: RiskLevel
    assessments: list[RiskAssessment] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_level": self.risk_level,
            "assessments": [
                {"node_id": a.node_id, "risk_level": a.risk_level, "reasons": a.reasons}
                for a in self.assessments
            ],
        }


_DANGEROUS_PATTERNS = [
    "delete", "drop", "truncate", "rm -rf", "format",
    "password", "secret", "api_key", "token",
    "production", "prod_",
]

_HIGH_RISK_ACTIONS = [
    "deploy", "release", "publish", "migrate",
    "money", "payment", "transfer", "refund",
]


def _assess_node_risk(description: str, agent_slug: str) -> RiskAssessment:
    text = f"{description} {agent_slug}".lower()
    reasons: list[str] = []

    for pat in _DANGEROUS_PATTERNS:
        if pat in text:
            reasons.append(f"contains dangerous pattern: {pat}")

    for action in _HIGH_RISK_ACTIONS:
        if action in text:
            reasons.append(f"high-risk action: {action}")

    if reasons:
        level: RiskLevel = "CRITICAL" if any(p in text for p in ["rm -rf", "drop", "truncate"]) else "HIGH"
    else:
        level = "LOW"

    return RiskAssessment(node_id="", risk_level=level, reasons=reasons)


async def security_gate_node(
    *,
    run_id: str,
    dag_plan: Any,
) -> SecurityGateResult:
    """风险分级节点 — 仅判风险等级, 不做 interrupt."""
    assessments: list[RiskAssessment] = []
    for node in getattr(dag_plan, "nodes", []):
        desc = getattr(node, "description", "") or getattr(node, "task_description", "")
        slug = getattr(node, "agent_slug", "")
        assess = _assess_node_risk(str(desc), str(slug))
        assess.node_id = getattr(node, "node_id", "")
        assessments.append(assess)

    max_rank = -1
    max_level: RiskLevel = "LOW"
    for a in assessments:
        rank = _risk_rank(a.risk_level)
        if rank > max_rank:
            max_rank = rank
            max_level = a.risk_level

    logger.info(
        f"[security_gate] run={run_id} risk_level={max_level} "
        f"assessed_nodes={len(assessments)}"
    )
    return SecurityGateResult(risk_level=max_level, assessments=assessments)


@dataclass
class ApprovalResult:
    status: Literal["approved", "rejected", "timeout"]
    auto: bool = False
    request_id: str | None = None
    comment: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "auto": self.auto,
            "request_id": self.request_id,
            "comment": self.comment,
        }


async def approval_node(
    *,
    run_id: str,
    risk_level: str,
    requester_uid: str = "system",
) -> ApprovalResult:
    """审批节点 — LOW 自动通过 / MEDIUM 通知 / HIGH+ 阻塞等待."""
    level = risk_level.upper() if risk_level else "CRITICAL"

    if level == "LOW":
        return ApprovalResult(status="approved", auto=True)

    if level == "MEDIUM":
        logger.info(f"[approval] run={run_id} risk=MEDIUM, async notify only")
        return ApprovalResult(status="approved", auto=True, comment="medium risk auto-approved with notification")

    try:
        from agentportcore.engine.application.use_cases.hitl_service import (
            HITLApprovalService,
        )

        hitl = HITLApprovalService()

        if level == "CRITICAL":
            multi_requests = hitl.create_multi_level_request(
                run_id=run_id,
                step_id="approval",
                tool_name="workflow_approval_critical",
                tool_args={"risk_level": level},
                risk_level=level,
                reason=f"CRITICAL risk task requires multi-level approval",
                requester_uid=requester_uid,
            )
            logger.info(
                f"[approval] run={run_id} risk=CRITICAL, multi-level approval "
                f"chain={len(multi_requests)} levels"
            )
            resolved = await hitl.wait_for_multi_level_approval(multi_requests)
            status_value = resolved.status.value if hasattr(resolved.status, "value") else str(resolved.status)
            return ApprovalResult(
                status=status_value,  # type: ignore[arg-type]
                auto=False,
                request_id=multi_requests[0].request_id,
                comment=f"multi-level approval result: {resolved.approver_comment or status_value}",
            )

        request = hitl.create_request(
            run_id=run_id,
            step_id="approval",
            tool_name="workflow_approval",
            tool_args={"risk_level": level},
            risk_level=level,
            reason=f"{level} risk task requires human approval",
            requester_uid=requester_uid,
        )
        logger.info(f"[approval] run={run_id} risk={level}, waiting for approval request={request.request_id}")
        resolved = await hitl.wait_for_approval(request.request_id)
        status_value = resolved.status.value if hasattr(resolved.status, "value") else str(resolved.status)
        return ApprovalResult(
            status=status_value,  # type: ignore[arg-type]
            auto=False,
            request_id=request.request_id,
            comment=resolved.approver_comment,
        )
    except Exception as exc:
        logger.error(f"[approval] run={run_id} approval service error: {exc}")
        return ApprovalResult(status="rejected", auto=False, comment=f"approval service error: {exc}")


@dataclass
class ComplianceResult:
    status: Literal["compliant", "non_compliant"]
    violations: list[str] = field(default_factory=list)
    degraded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "violations": self.violations, "degraded": self.degraded}


async def closure_node(
    *,
    run_id: str,
    run_status: str = "completed",
    final_output: str | None = None,
    compliance_violations: list[str] | None = None,
    degraded: bool = False,
) -> ComplianceResult:
    """合规闭环节点 — 审计/资源释放/合规校验."""
    sanitized_output = final_output or ""
    try:
        from agentportcore.engine.planning.execution_service import ExecutionService

        sanitized_output = ExecutionService.sanitize_pii(sanitized_output, tier="external")
    except Exception as exc:
        logger.debug(f"[closure] pii sanitize skipped: {exc}")

    try:
        from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger

        audit_logger.log(
            actor_id="system",
            action=f"run_{run_status}",
            resource_type="run",
            resource_id=run_id,
            before={"status": "running"},
            after={"status": run_status},
            metadata={"final_output_preview": sanitized_output[:200]},
        )
    except Exception as exc:
        logger.debug(f"[closure] audit log failed: {exc}")

    run_degraded = bool(degraded)
    try:
        from agentportcore.engine.domain.dynamic.services.sla_monitor import (
            get_sla_monitor,
            unregister_sla_monitor,
        )

        monitor = get_sla_monitor(run_id)
        if monitor is not None:
            run_degraded = run_degraded or bool(getattr(monitor, "degraded", False))
            await monitor.stop()
            unregister_sla_monitor(run_id)
    except Exception as exc:
        logger.debug(f"[closure] sla monitor stop failed: {exc}")

    violations = list(compliance_violations or [])
    try:
        from agentportcore.engine.application.deps import run_repository

        run = await run_repository.get(run_id)
        if run is not None:
            if getattr(run, "status", None) == "sla_timeout":
                violations.append("SLA timeout exceeded")
    except Exception:
        pass

    if run_degraded:
        violations.append("SLA timeout exceeded (degraded output)")

    status: Literal["compliant", "non_compliant"] = (
        "non_compliant" if violations else "compliant"
    )
    if violations:
        logger.warning(f"[closure] run={run_id} non_compliant: {violations}")
    else:
        logger.info(f"[closure] run={run_id} compliant")

    return ComplianceResult(status=status, violations=violations, degraded=run_degraded)