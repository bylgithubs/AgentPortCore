from __future__ import annotations

from dataclasses import dataclass, field

from agentportcore.engine.domain.value_objects.tool_security_gateway import (
    ToolCallDecision,
    ToolSecurityGateway,
    ToolValidationResult,
    tool_security_gateway,
)

__all__ = [
    "ToolCallDecision",
    "ToolSecurityGateway",
    "ToolSecurityPolicy",
    "ToolValidationResult",
    "tool_security_gateway",
]


@dataclass
class ToolSecurityPolicy:
    allowlist: list[str] = field(default_factory=list)
    denylist: list[str] = field(default_factory=list)
    max_calls_per_minute: int = 60
    require_approval_for: list[str] = field(default_factory=list)
    parameter_schemas: dict[str, dict] = field(default_factory=dict)
    sensitive_paths: list[str] = field(default_factory=list)
