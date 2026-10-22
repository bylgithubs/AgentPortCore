from __future__ import annotations

import pytest
from agentportcore.engine.domain.value_objects.tool_security_gateway import ToolCallDecision, tool_security_gateway


@pytest.mark.asyncio
async def test_deny_listed_tool():
    tool_security_gateway.set_denylist(["rm -rf"])
    result = await tool_security_gateway.check(tool_name="rm -rf", tool_args={"path": "/"})
    assert result.decision == ToolCallDecision.DENY


@pytest.mark.asyncio
async def test_require_approval_for_dangerous_keywords():
    result = await tool_security_gateway.check(tool_name="delete_database", tool_args={"name": "users"})
    assert result.decision == ToolCallDecision.REQUIRE_APPROVAL


@pytest.mark.asyncio
async def test_allow_safe_tool_in_allowlist():
    tool_security_gateway.set_allowlist(["simple_search"])
    result = await tool_security_gateway.check(tool_name="simple_search", tool_args={"query": "hello"})
    assert result.decision == ToolCallDecision.ALLOW
