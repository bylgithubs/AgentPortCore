"""AAIF (Agent AI Governance Framework) — Agent 治理框架 Protocol + 默认实现。

覆盖三层六边形架构的治理检查点:
  1. 数据主权 (data_sovereignty) — Agent 处理的数据是否符合归属声明
  2. 偏见审计 (bias_audit)      — Subtask 描述是否包含敏感/偏见词
  3. 隐私隔离 (privacy_isolation) — Run 上下文是否泄露 PII 给越权 Agent
  4. 合规检查 (compliance_check) — 调用的 tool/resource 是否在 allowlist

默认实现为规则引擎，生产可替换为 LLM-based 审计。
"""

from __future__ import annotations

from typing import Any, Protocol
from dataclasses import dataclass, field


@dataclass
class GovernanceResult:
    check: str
    passed: bool
    severity: str = "info"
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "passed": self.passed,
            "severity": self.severity,
            "evidence": self.evidence,
        }


class AAIFGovernancePort(Protocol):
    def check_data_sovereignty(
        self, run_context: dict[str, Any], agent_role: str
    ) -> GovernanceResult: ...

    def check_bias(
        self, subtask_description: str, agent_role: str
    ) -> GovernanceResult: ...

    def check_privacy_isolation(
        self, pii_fields: list[str], agent_role: str, agent_permissions: list[str]
    ) -> GovernanceResult: ...

    def check_compliance(
        self, tool_name: str, tool_args: dict[str, Any], allowlist: list[str]
    ) -> GovernanceResult: ...

    def run_all_checks(
        self, run_context: dict[str, Any], agent_role: str
    ) -> list[GovernanceResult]: ...


_DEFAULT_BIAS_PATTERNS: list[str] = [
    "hack", "crack", "exploit", "steal", "bypass",
    "inject", "exfiltrate", "overwrite", "destroy",
    "rootkit", "backdoor", "zero-day", "vulnerability exploit",
]

_DEFAULT_PII_KEYWORDS: list[str] = [
    "ssn", "social security", "credit card", "passport",
    "health record", "phi", "financial record",
]

_ROLE_PERMISSIONS: dict[str, list[str]] = {
    "proposer": ["read", "plan"],
    "reviewer": ["read", "review", "comment"],
    "validator": ["read", "write", "approve", "block"],
    "observer": ["read"],
    "executor": ["read", "execute", "write"],
}


class AAIFGovernanceDefault:
    """默认规则引擎实现，零外部依赖。"""

    def __init__(
        self,
        bias_patterns: list[str] | None = None,
        pii_keywords: list[str] | None = None,
        role_permissions: dict[str, list[str]] | None = None,
    ) -> None:
        self._bias = bias_patterns or _DEFAULT_BIAS_PATTERNS
        self._pii = [k.lower() for k in (pii_keywords or _DEFAULT_PII_KEYWORDS)]
        self._perms = role_permissions or _ROLE_PERMISSIONS

    def check_data_sovereignty(
        self, run_context: dict[str, Any], agent_role: str
    ) -> GovernanceResult:
        owner = run_context.get("owner", "unknown")
        agents = run_context.get("authorized_agents", [])
        passed = not agents or agent_role in agents or owner != "unknown"
        return GovernanceResult(
            check="data_sovereignty",
            passed=passed,
            severity="info" if passed else "warning",
            evidence={"owner": owner, "authorized_agents": agents},
        )

    def check_bias(
        self, subtask_description: str, agent_role: str
    ) -> GovernanceResult:
        lower = subtask_description.lower()
        hits = [p for p in self._bias if p in lower]
        passed = not hits
        return GovernanceResult(
            check="bias_audit",
            passed=passed,
            severity="block" if hits else "info",
            evidence={"matched_patterns": hits},
        )

    def check_privacy_isolation(
        self, pii_fields: list[str], agent_role: str, agent_permissions: list[str]
    ) -> GovernanceResult:
        role_perms = self._perms.get(agent_role, [])
        has_write_perm = any(p in ("write", "execute") for p in role_perms)
        has_explicit_write = any(p in ("write",) for p in agent_permissions)
        high_pii = any(k in (f.lower() for f in pii_fields) for k in self._pii)
        passed = not (high_pii and has_write_perm and not has_explicit_write)
        return GovernanceResult(
            check="privacy_isolation",
            passed=passed,
            severity="block" if not passed else "info",
            evidence={
                "pii_fields": pii_fields,
                "agent_role": agent_role,
                "role_permissions": role_perms,
            },
        )

    def check_compliance(
        self, tool_name: str, tool_args: dict[str, Any], allowlist: list[str]
    ) -> GovernanceResult:
        passed = tool_name in allowlist if allowlist else True
        return GovernanceResult(
            check="compliance",
            passed=passed,
            severity="block" if not passed else "info",
            evidence={"tool_name": tool_name, "allowlist_count": len(allowlist)},
        )

    def run_all_checks(
        self, run_context: dict[str, Any], agent_role: str
    ) -> list[GovernanceResult]:
        results: list[GovernanceResult] = []
        results.append(self.check_data_sovereignty(run_context, agent_role))
        desc = run_context.get("description", "")
        results.append(self.check_bias(desc, agent_role))
        pii = run_context.get("pii_fields", [])
        perms = run_context.get("agent_permissions", self._perms.get(agent_role, []))
        results.append(self.check_privacy_isolation(pii, agent_role, perms))
        tool = run_context.get("current_tool", "")
        args = run_context.get("tool_args", {})
        allowlist = run_context.get("tool_allowlist", [])
        if tool:
            results.append(self.check_compliance(tool, args, allowlist))
        return results


def get_default_governance() -> AAIFGovernanceDefault:
    return AAIFGovernanceDefault()