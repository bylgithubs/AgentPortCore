import asyncio

import pytest
from agentportcore.engine.domain.value_objects.tool_security_gateway import (
    ToolCallDecision,
    ToolSecurityGateway,
)


@pytest.fixture
def gateway() -> ToolSecurityGateway:
    return ToolSecurityGateway()


async def _check(gateway: ToolSecurityGateway, **kwargs):
    return await gateway.check(**kwargs)


def test_allowlist_blocked(gateway: ToolSecurityGateway) -> None:
    gateway.set_allowlist(["safe_tool"])
    result = asyncio.run(_check(gateway, tool_name="dangerous_tool", tool_args={}))
    assert result.decision == ToolCallDecision.DENY


def test_allowlist_allowed(gateway: ToolSecurityGateway) -> None:
    gateway.set_allowlist(["safe_tool"])
    result = asyncio.run(_check(gateway, tool_name="safe_tool", tool_args={}))
    assert result.decision == ToolCallDecision.ALLOW


def test_denylist_blocked(gateway: ToolSecurityGateway) -> None:
    gateway.set_denylist(["blocked_tool"])
    result = asyncio.run(_check(gateway, tool_name="blocked_tool", tool_args={}))
    assert result.decision == ToolCallDecision.DENY


def test_param_validation_missing_required(gateway: ToolSecurityGateway) -> None:
    gateway.register_tool_schema(
        "query_db",
        {
            "type": "object",
            "required": ["sql"],
            "properties": {
                "sql": {"type": "string"},
                "timeout": {"type": "integer"},
            },
        },
    )
    result = asyncio.run(_check(gateway, tool_name="query_db", tool_args={}))
    assert result.decision == ToolCallDecision.DENY
    assert any("Missing required" in e for e in result.param_errors)


def test_param_validation_wrong_type(gateway: ToolSecurityGateway) -> None:
    gateway.register_tool_schema(
        "send_email",
        {
            "type": "object",
            "required": ["to"],
            "properties": {"to": {"type": "string"}},
        },
    )
    result = asyncio.run(_check(gateway, tool_name="send_email", tool_args={"to": 123}))
    assert result.decision == ToolCallDecision.DENY
    assert any("expected string" in e for e in result.param_errors)


def test_param_validation_valid(gateway: ToolSecurityGateway) -> None:
    gateway.register_tool_schema(
        "read_file",
        {
            "type": "object",
            "required": ["path"],
            "properties": {"path": {"type": "string"}},
        },
    )
    result = asyncio.run(_check(gateway, tool_name="read_file", tool_args={"path": "/tmp/a.txt"}))
    assert result.decision == ToolCallDecision.ALLOW


def test_sensitive_path_detected(gateway: ToolSecurityGateway) -> None:
    result = asyncio.run(_check(gateway, tool_name="read_file", tool_args={"path": "/etc/passwd"}))
    assert result.decision == ToolCallDecision.REQUIRE_APPROVAL
    assert result.needs_approval


def test_secret_keyword_detected(gateway: ToolSecurityGateway) -> None:
    result = asyncio.run(_check(gateway, tool_name="env_read", tool_args={"key": "AWS_SECRET_KEY"}))
    assert result.decision == ToolCallDecision.REQUIRE_APPROVAL


def test_destructive_tool_detected(gateway: ToolSecurityGateway) -> None:
    result = asyncio.run(_check(gateway, tool_name="delete_file", tool_args={"path": "/workspace/x.py"}))
    assert result.decision == ToolCallDecision.REQUIRE_APPROVAL


def test_approval_tool_requires_approval(gateway: ToolSecurityGateway) -> None:
    gateway.set_require_approval(["financial_transfer"])
    result = asyncio.run(_check(gateway, tool_name="financial_transfer", tool_args={"amount": 100}))
    assert result.decision == ToolCallDecision.REQUIRE_APPROVAL
    assert result.needs_approval


def test_clean_tool_allows(gateway: ToolSecurityGateway) -> None:
    result = asyncio.run(_check(gateway, tool_name="web_search", tool_args={"query": "python"}))
    assert result.decision == ToolCallDecision.ALLOW


def test_param_validation_disabled(gateway: ToolSecurityGateway) -> None:
    gateway.register_tool_schema(
        "read_file",
        {"required": ["path"], "properties": {"path": {"type": "string"}}},
    )
    result = asyncio.run(
        _check(
            gateway,
            tool_name="read_file",
            tool_args={"path": 123},
            enable_param_validation=False,
        )
    )
    assert result.decision == ToolCallDecision.ALLOW


def test_sideeffect_detection_disabled(gateway: ToolSecurityGateway) -> None:
    result = asyncio.run(
        _check(
            gateway,
            tool_name="read_file",
            tool_args={"path": "/etc/passwd"},
            enable_sideeffect_detection=False,
        )
    )
    assert result.decision == ToolCallDecision.ALLOW
