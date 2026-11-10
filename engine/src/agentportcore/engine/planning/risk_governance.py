"""HITL 三层风险治理引擎.

移植自 AgentOrch GovernanceEngine，适配 AgentPortCore 的 PG 动态配置体系。

四级风险分级:
  L0_AUTO      — 完全自动放行: 只读操作 (search/query/list/get)
  L1_THRESHOLD — 参数阈值自动审批: 写操作但参数在安全阈值内
  L2_APPROVAL  — 必须人工审批: 高危工具 (shell/write/external API)
  L3_REVIEW    — HITL Review 暂停: 全量人工审核后再执行
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from loguru import logger


class RiskLevel(IntEnum):
    L0_AUTO = 0
    L1_THRESHOLD = 1
    L2_APPROVAL = 2
    L3_REVIEW = 3


_TOOL_SAFE_KEYWORDS = frozenset({
    "read", "query", "search", "get", "list", "fetch", "lookup", "retrieve",
    "find", "select", "show", "view", "export", "download",
})

_TOOL_DANGEROUS_KEYWORDS = frozenset({
    "delete", "remove", "drop", "create", "update", "write", "insert",
    "execute", "shell", "command", "system", "run_script", "bash", "exec",
    "email", "send", "message", "notify", "payment", "transfer", "refund",
    "approve", "confirm", "modify", "alter", "truncate", "grant", "revoke",
    "shutdown", "reboot", "restart",
})


@dataclass
class ParamThresholdRule:
    param: str
    operator: str
    value: Any = 0
    risk_boost: RiskLevel = RiskLevel.L2_APPROVAL
    pattern: str | None = None


@dataclass
class RiskAssessment:
    risk_level: RiskLevel = RiskLevel.L0_AUTO
    tool_name: str = ""
    reason: str = ""
    requires_approval: bool = False
    requires_review: bool = False
    threshold: float | int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskRiskAssessment:
    task_id: str
    tool_name: str
    risk_level: RiskLevel
    reason: str
    requires_approval: bool
    requires_review: bool


_DEFAULT_PARAM_RULES: list[ParamThresholdRule] = [
    ParamThresholdRule(param="amount", operator="gt", value=10000, risk_boost=RiskLevel.L2_APPROVAL),
    ParamThresholdRule(param="refund_amount", operator="gt", value=1000, risk_boost=RiskLevel.L2_APPROVAL),
    ParamThresholdRule(param="delete_count", operator="gt", value=100, risk_boost=RiskLevel.L1_THRESHOLD),
    ParamThresholdRule(
        param="path",
        operator="match",
        pattern=r"/etc/|/root/|/var/log|/home/[a-zA-Z]+/.ssh",
        risk_boost=RiskLevel.L2_APPROVAL,
    ),
]

_COMPLEXITY_RISK_MAP = {
    "L1": RiskLevel.L0_AUTO,
    "L2": RiskLevel.L1_THRESHOLD,
    "L3": RiskLevel.L1_THRESHOLD,
    "L4": RiskLevel.L2_APPROVAL,
}


class RiskGovernanceEngine:
    """HITL 三层风险治理引擎 (单例)."""

    _instance: "RiskGovernanceEngine | None" = None

    def __new__(cls) -> "RiskGovernanceEngine":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._tool_overrides: dict[str, RiskLevel] = {}
        self._param_rules: list[ParamThresholdRule] = list(_DEFAULT_PARAM_RULES)
        self._safe_keywords = set(_TOOL_SAFE_KEYWORDS)
        self._dangerous_keywords = set(_TOOL_DANGEROUS_KEYWORDS)

    def register_tool_risk(self, tool_name: str, level: RiskLevel) -> None:
        self._tool_overrides[tool_name] = level

    def load_config(self, cfg: dict[str, Any]) -> None:
        """从 PG 动态配置加载规则.

        配置结构 (unified_runtime_config.security.governance):
        {
          "safe_keywords": [...],
          "dangerous_keywords": [...],
          "param_rules": [{"param": "amount", "operator": "gt", "value": 10000, "risk_boost": 2}],
          "tool_overrides": {"shell_exec": 3}
        }
        """
        if not isinstance(cfg, dict):
            return
        if isinstance(cfg.get("safe_keywords"), list):
            self._safe_keywords = set(cfg["safe_keywords"])
        if isinstance(cfg.get("dangerous_keywords"), list):
            self._dangerous_keywords = set(cfg["dangerous_keywords"])
        if isinstance(cfg.get("param_rules"), list):
            rules: list[ParamThresholdRule] = []
            for r in cfg["param_rules"]:
                if not isinstance(r, dict):
                    continue
                boost_raw = r.get("risk_boost", RiskLevel.L2_APPROVAL)
                try:
                    boost = RiskLevel(int(boost_raw))
                except (ValueError, TypeError):
                    boost = RiskLevel.L2_APPROVAL
                rules.append(ParamThresholdRule(
                    param=r.get("param", ""),
                    operator=r.get("operator", "gt"),
                    value=r.get("value", 0),
                    risk_boost=boost,
                    pattern=r.get("pattern"),
                ))
            if rules:
                self._param_rules = rules
        if isinstance(cfg.get("tool_overrides"), dict):
            for name, lvl in cfg["tool_overrides"].items():
                try:
                    self._tool_overrides[name] = RiskLevel(int(lvl))
                except (ValueError, TypeError):
                    pass

    def assess_tool(self, tool_name: str, tool_args: dict | None = None) -> RiskAssessment:
        tool_name_lower = (tool_name or "").lower()
        args = tool_args or {}

        if tool_name in self._tool_overrides:
            level = self._tool_overrides[tool_name]
            return RiskAssessment(
                risk_level=level,
                tool_name=tool_name,
                reason=f"tool override: {tool_name}",
                requires_approval=level >= RiskLevel.L2_APPROVAL,
                requires_review=level >= RiskLevel.L3_REVIEW,
            )

        risk = RiskLevel.L0_AUTO
        reason_parts: list[str] = []

        is_safe = any(kw in tool_name_lower for kw in self._safe_keywords)
        is_dangerous = any(kw in tool_name_lower for kw in self._dangerous_keywords)

        if is_dangerous and not is_safe:
            risk = RiskLevel.L2_APPROVAL
            reason_parts.append("dangerous keyword")
        elif is_dangerous and is_safe:
            risk = RiskLevel.L1_THRESHOLD
            reason_parts.append("mixed safe/dangerous")
        elif not is_dangerous and not is_safe:
            risk = RiskLevel.L1_THRESHOLD
            reason_parts.append("no keyword match")

        matched_threshold: float | int | None = None
        has_matching_param_rule = False
        threshold_triggered = False
        for rule in self._param_rules:
            if rule.param in args:
                has_matching_param_rule = True
                boosted = self._check_param_rule(args[rule.param], rule)
                if boosted is not None:
                    threshold_triggered = True
                    if boosted > risk:
                        risk = boosted
                    matched_threshold = rule.value
                    reason_parts.append(f"param {rule.param}={args[rule.param]} threshold")

        if (
            has_matching_param_rule
            and not threshold_triggered
            and risk >= RiskLevel.L2_APPROVAL
        ):
            risk = RiskLevel.L1_THRESHOLD
            reason_parts.append("param within safe threshold")

        return RiskAssessment(
            risk_level=risk,
            tool_name=tool_name,
            reason="; ".join(reason_parts) if reason_parts else "safe read operation",
            requires_approval=risk >= RiskLevel.L2_APPROVAL,
            requires_review=risk >= RiskLevel.L3_REVIEW,
            threshold=matched_threshold,
            metadata={"tool_args_keys": list(args.keys())[:10]},
        )

    def assess_complexity(self, complexity_level: str) -> RiskLevel:
        return _COMPLEXITY_RISK_MAP.get(complexity_level, RiskLevel.L1_THRESHOLD)

    def assess_plan(
        self,
        tasks: list[dict[str, Any]],
        complexity_level: str | None = None,
    ) -> list[TaskRiskAssessment]:
        """对计划中所有 task 进行批量风险评估."""
        base_risk = self.assess_complexity(complexity_level) if complexity_level else RiskLevel.L0_AUTO
        results: list[TaskRiskAssessment] = []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            task_id = task.get("task_id", "")
            tool_name = task.get("tool") or task.get("agent_slug") or ""
            tool_args = task.get("tool_args") or {}
            if not isinstance(tool_args, dict):
                tool_args = {}
            assessment = self.assess_tool(tool_name, tool_args)
            final_level = max(assessment.risk_level, base_risk) if base_risk > RiskLevel.L0_AUTO else assessment.risk_level
            results.append(TaskRiskAssessment(
                task_id=task_id,
                tool_name=tool_name,
                risk_level=final_level,
                reason=assessment.reason,
                requires_approval=final_level >= RiskLevel.L2_APPROVAL,
                requires_review=final_level >= RiskLevel.L3_REVIEW,
            ))
        return results

    @staticmethod
    def _check_param_rule(value: Any, rule: ParamThresholdRule) -> RiskLevel | None:
        op = rule.operator
        try:
            if op == "gt" and isinstance(value, (int, float)):
                return rule.risk_boost if value > rule.value else None
            if op == "gte" and isinstance(value, (int, float)):
                return rule.risk_boost if value >= rule.value else None
            if op == "lt" and isinstance(value, (int, float)):
                return rule.risk_boost if value < rule.value else None
            if op == "match" and isinstance(value, str) and rule.pattern:
                if re.search(rule.pattern, value):
                    return rule.risk_boost
        except Exception:
            pass
        return None


def get_risk_governance_engine() -> RiskGovernanceEngine:
    return RiskGovernanceEngine()


async def load_governance_config_from_pg() -> dict[str, Any]:
    """从 PG unified_runtime_config 加载 governance 配置."""
    try:
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5
        cfg = await ConfigDomainLoaderV5().load_all()
        security = cfg.get("security", {}) if isinstance(cfg, dict) else {}
        gov = security.get("governance", {}) if isinstance(security, dict) else {}
        return gov if isinstance(gov, dict) else {}
    except Exception as exc:
        logger.debug(f"[risk_governance] pg config load skipped: {exc}")
        return {}


__all__ = [
    "RiskLevel",
    "RiskAssessment",
    "TaskRiskAssessment",
    "RiskGovernanceEngine",
    "get_risk_governance_engine",
    "load_governance_config_from_pg",
]