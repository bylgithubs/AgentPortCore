from __future__ import annotations

import enum
import json
import re
from dataclasses import dataclass, field
from typing import Any


class ToolCallDecision(enum.StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


@dataclass
class ToolValidationResult:
    decision: ToolCallDecision
    reason: str
    param_errors: list[str] = field(default_factory=list)
    sideeffect_flags: list[str] = field(default_factory=list)
    needs_approval: bool = False


SENSITIVE_PATH_PATTERNS: list[re.Pattern] = [
    re.compile(r"/etc/passwd"),
    re.compile(r"/etc/shadow"),
    re.compile(r"/etc/ssh"),
    re.compile(r"~/.ssh/"),
    re.compile(r"\.env", re.IGNORECASE),
    re.compile(r"aws_?secret", re.IGNORECASE),
    re.compile(r"api_?key", re.IGNORECASE),
    re.compile(r"password", re.IGNORECASE),
    re.compile(r"token", re.IGNORECASE),
    re.compile(r"secret", re.IGNORECASE),
]

DESTRUCTIVE_OPERATION_KEYWORDS: list[str] = [
    "delete",
    "remove",
    "rm ",
    "drop",
    "truncate",
    "unlink",
    "wipe",
    "format",
    "mkfs",
]


class ToolSecurityGateway:
    """三层 Tool 安全闸门

    Layer 1: 权限检查 — allowlist/denylist（谁能调什么）
    Layer 2: 参数校验 — JSON Schema 校验（参数是否合法）
    Layer 3: 副作用检测 — 敏感路径匹配 + 破坏性操作检测
    """

    def __init__(self) -> None:
        self._tool_schemas: dict[str, dict] = {}
        self._allowlist: set[str] | None = None
        self._denylist: set[str] = set()
        self._sensitive_paths: list[re.Pattern] = list(SENSITIVE_PATH_PATTERNS)
        self._require_approval_tools: set[str] = set()

    def register_tool_schema(self, tool_name: str, schema: dict) -> None:
        self._tool_schemas[tool_name] = schema

    def set_allowlist(self, tools: list[str] | None) -> None:
        self._allowlist = set(tools) if tools else None

    def set_denylist(self, tools: list[str]) -> None:
        self._denylist = set(tools)

    def set_require_approval(self, tools: list[str]) -> None:
        self._require_approval_tools = set(tools)

    async def check(
        self,
        *,
        tool_name: str,
        tool_args: dict[str, Any],
        enable_param_validation: bool = True,
        enable_sideeffect_detection: bool = True,
    ) -> ToolValidationResult:
        if self._allowlist is not None and tool_name not in self._allowlist:
            return ToolValidationResult(
                decision=ToolCallDecision.DENY,
                reason=f"Tool {tool_name} not in allowlist",
            )

        if tool_name in self._denylist:
            return ToolValidationResult(
                decision=ToolCallDecision.DENY,
                reason=f"Tool {tool_name} is in denylist",
            )

        param_errors: list[str] = []
        if enable_param_validation and tool_name in self._tool_schemas:
            param_errors = self._validate_against_schema(tool_args, self._tool_schemas[tool_name])

        sideeffect_flags: list[str] = []
        if enable_sideeffect_detection:
            sideeffect_flags = self._detect_sideeffects(tool_name, tool_args)

        needs_approval = tool_name in self._require_approval_tools or bool(sideeffect_flags)

        if param_errors:
            return ToolValidationResult(
                decision=ToolCallDecision.DENY,
                reason="Parameter validation failed",
                param_errors=param_errors,
            )

        if needs_approval:
            return ToolValidationResult(
                decision=ToolCallDecision.REQUIRE_APPROVAL,
                reason="Tool call requires manual approval",
                sideeffect_flags=sideeffect_flags,
                needs_approval=True,
            )

        return ToolValidationResult(
            decision=ToolCallDecision.ALLOW,
            reason="OK",
            sideeffect_flags=sideeffect_flags,
        )

    def _validate_against_schema(self, args: dict, schema: dict) -> list[str]:
        errors: list[str] = []
        required = schema.get("required", [])
        properties = schema.get("properties", {})

        for field_name in required:
            if field_name not in args or args[field_name] is None:
                errors.append(f"Missing required parameter: {field_name}")

        for field_name, value in args.items():
            if field_name in properties:
                prop_schema = properties[field_name]
                expected_type = prop_schema.get("type")
                if expected_type == "string" and not isinstance(value, str):
                    errors.append(f"Parameter {field_name} expected string, got {type(value).__name__}")
                elif expected_type == "integer" and not isinstance(value, int):
                    errors.append(f"Parameter {field_name} expected integer, got {type(value).__name__}")
                elif expected_type == "number" and not isinstance(value, (int, float)):
                    errors.append(f"Parameter {field_name} expected number, got {type(value).__name__}")
                elif expected_type == "boolean" and not isinstance(value, bool):
                    errors.append(f"Parameter {field_name} expected boolean, got {type(value).__name__}")

                enum_values = prop_schema.get("enum")
                if enum_values and value not in enum_values:
                    errors.append(f"Parameter {field_name} value {value!r} not in allowed values {enum_values}")

        return errors

    def _detect_sideeffects(self, tool_name: str, args: dict) -> list[str]:
        flags: list[str] = []
        args_str = json.dumps(args, default=str).lower()

        for pattern in self._sensitive_paths:
            if pattern.search(args_str):
                flags.append(f"Sensitive path detected matching {pattern.pattern}")
                break

        for keyword in DESTRUCTIVE_OPERATION_KEYWORDS:
            if keyword in tool_name.lower() or keyword in args_str:
                flags.append(f"Destructive operation keyword detected: {keyword}")
                break

        return flags


tool_security_gateway = ToolSecurityGateway()
