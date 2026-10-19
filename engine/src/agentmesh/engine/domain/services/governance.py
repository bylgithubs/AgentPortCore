from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class RiskLevel(int, Enum):
    L0_AUTO = 0
    L1_THRESHOLD = 1
    L2_APPROVAL = 2
    L3_REVIEW = 3


TOOL_SAFE_KEYWORDS = {
    "read",
    "query",
    "search",
    "get",
    "list",
    "fetch",
    "lookup",
    "retrieve",
}
TOOL_DANGEROUS_KEYWORDS = {
    "delete",
    "remove",
    "drop",
    "create",
    "update",
    "write",
    "insert",
    "execute",
    "shell",
    "command",
    "system",
    "run_script",
    "bash",
    "exec",
    "email",
    "send",
    "message",
    "notify",
    "payment",
    "transfer",
    "refund",
    "approve",
    "confirm",
}

PARAM_THRESHOLD_RULES: list[dict[str, Any]] = [
    {"param": "amount", "operator": "gt", "value": 10000, "risk_boost": RiskLevel.L2_APPROVAL},
    {"param": "refund_amount", "operator": "gt", "value": 1000, "risk_boost": RiskLevel.L2_APPROVAL},
    {"param": "delete_count", "operator": "gt", "value": 100, "risk_boost": RiskLevel.L1_THRESHOLD},
    {
        "param": "path",
        "operator": "match",
        "pattern": r"/etc/|/root/|/var/log|/home/[a-zA-Z]+/.ssh",
        "value": 0,
        "risk_boost": RiskLevel.L2_APPROVAL,
    },
]


@dataclass
class RiskAssessment:
    risk_level: RiskLevel = RiskLevel.L0_AUTO
    tool_name: str = ""
    reason: str = ""
    requires_approval: bool = False
    requires_review: bool = False
    threshold: float | int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class GovernanceEngine:
    """三层 HITL 风险分级引擎

    Level 0 — 完全自动：只读操作（搜索、查询、总结）
    Level 1 — 参数阈值自动审批：写操作但金额<1万、删除<100条（动态策略）
    Level 2 — 必须人工审批：高敏感工具（shell、写文件、external API）
    Level 3 — HITL Review：Agent 决策后先 pause，人工确认后再执行
    """

    _instance: GovernanceEngine | None = None

    def __new__(cls) -> GovernanceEngine:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._tool_overrides: dict[str, RiskLevel] = {}
        self._param_rules = list(PARAM_THRESHOLD_RULES)

    def register_tool_risk(self, tool_name: str, level: RiskLevel) -> None:
        self._tool_overrides[tool_name] = level

    def assess_tool(self, tool_name: str, tool_args: dict | None = None) -> RiskAssessment:
        tool_name_lower = tool_name.lower()
        args = tool_args or {}

        if tool_name in self._tool_overrides:
            level = self._tool_overrides[tool_name]
            return RiskAssessment(
                risk_level=level,
                tool_name=tool_name,
                reason=f"Tool {tool_name} has explicit risk override",
                requires_approval=level >= RiskLevel.L2_APPROVAL,
                requires_review=level >= RiskLevel.L3_REVIEW,
            )

        risk = RiskLevel.L0_AUTO
        reason_parts: list[str] = []

        is_safe = any(kw in tool_name_lower for kw in TOOL_SAFE_KEYWORDS)
        is_dangerous = any(kw in tool_name_lower for kw in TOOL_DANGEROUS_KEYWORDS)

        if is_dangerous and not is_safe:
            risk = RiskLevel.L2_APPROVAL
            reason_parts.append("Tool name contains dangerous keywords")

        elif is_dangerous and is_safe:
            risk = RiskLevel.L1_THRESHOLD
            reason_parts.append("Tool name mixed safe/dangerous")

        elif not is_dangerous and not is_safe:
            risk = RiskLevel.L1_THRESHOLD
            reason_parts.append("Tool name has no keyword match")

        for rule in self._param_rules:
            param_name = rule["param"]
            if param_name in args:
                param_value = args[param_name]
                boosted = self._check_param_rule(param_value, rule)
                if boosted is not None and boosted > risk:
                    risk = boosted
                    reason_parts.append(f"Param {param_name}={param_value} triggered threshold")

        return RiskAssessment(
            risk_level=risk,
            tool_name=tool_name,
            reason="; ".join(reason_parts) if reason_parts else "Safe read operation",
            requires_approval=risk >= RiskLevel.L2_APPROVAL,
            requires_review=risk >= RiskLevel.L3_REVIEW,
            threshold=rule.get("value") if rule.get("param") in args else None,
            metadata={"tool_args_keys": list(args.keys())[:10]},
        )

    @staticmethod
    def _check_param_rule(value: Any, rule: dict) -> RiskLevel | None:
        operator = rule["operator"]
        threshold = rule["value"]
        boosted = rule["risk_boost"]

        try:
            if operator == "gt" and isinstance(value, (int, float)):
                return boosted if value > threshold else None
            elif operator == "gte" and isinstance(value, (int, float)):
                return boosted if value >= threshold else None
            elif operator == "match" and isinstance(value, str):
                import re

                if re.search(rule["pattern"], value):
                    return boosted
        except Exception:
            pass
        return None

    def assess_agent_complexity(
        self, complexity_level: str, agent_slug: str, plan_type: str | None = None
    ) -> RiskLevel:
        mapping = {
            "L1": RiskLevel.L0_AUTO,
            "L2": RiskLevel.L1_THRESHOLD,
            "L3": RiskLevel.L1_THRESHOLD,
            "L4": RiskLevel.L2_APPROVAL,
        }
        return mapping.get(complexity_level, RiskLevel.L1_THRESHOLD)


governance = GovernanceEngine()
