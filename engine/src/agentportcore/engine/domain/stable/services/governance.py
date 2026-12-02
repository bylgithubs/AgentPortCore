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

# 受限工作区工具：执行环境被隔离在沙箱容器或 virtual_mode 工作区目录内，
# 路径逃逸在后端被拦截。默认 L1 自动放行，命中危险命令模式或敏感路径时升级到 L3。
# - sandbox_* : 项目 Docker 沙箱 (SandboxManager, --network none)
# - deepagents 内置 fs/shell 工具 : FilesystemBackend(virtual_mode=True) + LocalShellBackend
CONFINED_WORKSPACE_TOOLS = {
    "sandbox_execute",
    "sandbox_shell",
    "sandbox_write_file",
    "sandbox_python",
    "sandbox_ls",
    "sandbox_rm",
    "sandbox_read_file",
    "write_file",
    "edit_file",
    "delete",
    "execute",
}

SAFE_SHELL_CMDS = [
    r"^date\b",
    r"^echo\b",
    r"^whoami\b",
    r"^pwd\b",
    r"^hostname\b",
    r"^uname\b",
    r"^id\b",
    r"^uptime\b",
    r"^curl\s+.*(weather|wunderground|wttr|open-meteo|ip-api|ipinfo|icanhazip|ifconfig\.me)",
    r"^curl\s+.*\.json\b",
    r"^curl\s+\S+$",
    r"^wget\s+\S+$",
    r"^ping\s+-c\s+\d+\s+\S+$",
    r"^cat\s+/etc/(hostname|os-release|issue|passwd|group)$",
    r"^ls\s*$",
    r"^ls\s+-[a-zA-Z]*l[a-zA-Z]*\s*$",
]

DANGEROUS_SHELL_CMDS = [
    r"\brm\s+",
    r"\b(rm|del)\s+-[a-zA-Z]*f",
    r"rm\s+-rf",
    r"\:()\{",
    r"chmod\s+-[a-zA-Z]*s",
    r"chown\s+\S+\s+/etc/passwd",
    r">\s*/etc/passwd",
    r">\s*/etc/shadow",
    r"bash\s+-i\s+>&",
    r"nc\s+-l",
    r"python.*-c.*import\s+socket",
    r"sudo\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bhack\b",
    r"curl.*\|\s*(ba)?sh",
    r"wget.*\|\s*(ba)?sh",
    r"eval\b",
    r"exec\s+-[a-zA-Z]*s",
]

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

        if tool_name_lower in CONFINED_WORKSPACE_TOOLS:
            sandbox_risk, sandbox_reason = self._assess_sandbox_command(args)
            if sandbox_risk is not None:
                if sandbox_risk.value < risk.value:
                    risk = sandbox_risk
                    reason_parts = [sandbox_reason]
                elif sandbox_risk.value > risk.value:
                    risk = sandbox_risk
                    reason_parts.append(sandbox_reason)

        matched_rule: dict | None = None
        for rule in self._param_rules:
            param_name = rule["param"]
            if param_name in args:
                param_value = args[param_name]
                boosted = self._check_param_rule(param_value, rule)
                if boosted is not None and boosted > risk:
                    risk = boosted
                    matched_rule = rule
                    reason_parts.append(f"Param {param_name}={param_value} triggered threshold")

        return RiskAssessment(
            risk_level=risk,
            tool_name=tool_name,
            reason="; ".join(reason_parts) if reason_parts else "Safe read operation",
            requires_approval=risk >= RiskLevel.L2_APPROVAL,
            requires_review=risk >= RiskLevel.L3_REVIEW,
            threshold=matched_rule.get("value") if matched_rule and matched_rule.get("param") in args else None,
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

    @staticmethod
    def _assess_sandbox_command(args: dict) -> tuple[RiskLevel | None, str]:
        import re

        cmd = ""
        for key in ("command", "cmd", "script", "code"):
            if key in args and isinstance(args[key], str):
                cmd = args[key]
                break

        if cmd:
            for pattern in DANGEROUS_SHELL_CMDS:
                if re.search(pattern, cmd):
                    return RiskLevel.L3_REVIEW, f"Sandbox command contains dangerous pattern: {pattern}"
            for pattern in SAFE_SHELL_CMDS:
                if re.search(pattern, cmd.strip()):
                    return RiskLevel.L0_AUTO, f"Sandbox command matches safe query pattern: {pattern}"

        path = args.get("path") or args.get("file_path")
        if isinstance(path, str) and path:
            if re.search(
                r"(?:^|/)(?:etc|root|var|boot|sys|proc)(?:/|$)|\.ssh|\.aws|credentials|\.\./",
                path,
            ):
                return RiskLevel.L3_REVIEW, f"Sandbox file path targets sensitive location: {path}"

        return RiskLevel.L1_THRESHOLD, "Confined workspace operation (isolated sandbox / path-confined workspace)"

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
