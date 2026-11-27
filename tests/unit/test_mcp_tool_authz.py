from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "engine" / "src"))

from agentportcore.engine.infrastructure.authz.memory_adapter import InMemoryPermissionAdapter


class _BoomAdapter:
    """模拟授权基础设施异常: authorize 抛错 → fail-close 拒绝."""

    async def grant(self, *args, **kwargs):
        return None

    async def revoke(self, *args, **kwargs):
        return None

    async def authorize(self, *args, **kwargs):
        raise RuntimeError("authz infra down")


@pytest.fixture
def patched_adapter(monkeypatch):
    """将全局 get_permission_adapter 替换为独立内存适配器, 避免依赖 PG."""
    from agentportcore.engine.infrastructure.postgres import permission_adapter as pa_mod

    adapter = InMemoryPermissionAdapter()
    monkeypatch.setattr(pa_mod, "get_permission_adapter", lambda: adapter)
    return adapter


def _make_tool(name: str, permissions: list[str] | None = None):
    from agentportcore.engine.protocol.mcp_server import MCPTool

    reached: list[str] = []

    def _handler(**kwargs):
        reached.append("ran")
        return "ok"

    tool = MCPTool(
        name=name,
        description="dynamic tool",
        input_schema={"type": "object"},
        handler=_handler,
        permissions=permissions or [],
    )
    return tool, reached


# ── 7.3.9 第三方动态工具自动纳管 ──
@pytest.mark.asyncio
async def test_register_with_owner_marks_managed_and_grants_owner(patched_adapter):
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, _ = _make_tool("dyn-1")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1")

    assert "dyn-1" in mgr._managed_tools
    assert mgr._tool_ownership["dyn-1"] == {"owner_uid": "u1", "tenant_id": "t1", "visibility": "owner"}

    # 直接 await grant 确定性写入 (生产路径由 safe_create_task 调度, 见下一条测试)
    await mgr._grant_tool_ownership("dyn-1", "u1", "t1", "owner")
    assert await patched_adapter.authorize("tool", "dyn-1", "u1", action="invoke", tenant_id="t1") is True


@pytest.mark.asyncio
async def test_register_tool_schedules_grant_task(patched_adapter):
    import asyncio

    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, _ = _make_tool("sched-1")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1")

    # 让出事件循环, 让 fire-and-forget grant 任务执行
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert await patched_adapter.authorize("tool", "sched-1", "u1", action="invoke", tenant_id="t1") is True


@pytest.mark.asyncio
async def test_managed_tool_owner_can_invoke(patched_adapter):
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("dyn-2")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1")
    await mgr._grant_tool_ownership("dyn-2", "u1", "t1", "owner")

    resp = await mgr.call_tool("dyn-2", {}, context={"uid": "u1", "tenant_id": "t1"})
    assert resp["isError"] is False
    assert reached == ["ran"]


@pytest.mark.asyncio
async def test_managed_tool_denies_non_owner(patched_adapter):
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("dyn-3")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1")
    await mgr._grant_tool_ownership("dyn-3", "u1", "t1", "owner")

    resp = await mgr.call_tool("dyn-3", {}, context={"uid": "attacker", "tenant_id": "t1"})
    assert resp["isError"] is True
    assert "not authorized" in resp["content"][0]["text"]
    assert reached == []


@pytest.mark.asyncio
async def test_managed_tool_denies_when_caller_uid_missing(patched_adapter):
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("dyn-4")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1")
    await mgr._grant_tool_ownership("dyn-4", "u1", "t1", "owner")

    # 未透传调用方身份 → fail-close 拒绝
    resp = await mgr.call_tool("dyn-4", {}, context={})
    assert resp["isError"] is True
    assert reached == []


@pytest.mark.asyncio
async def test_managed_tool_fail_close_on_infra_error(monkeypatch):
    from agentportcore.engine.infrastructure.postgres import permission_adapter as pa_mod
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    monkeypatch.setattr(pa_mod, "get_permission_adapter", lambda: _BoomAdapter())

    mgr = MCPServerManager()
    tool, reached = _make_tool("dyn-5")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1")
    await mgr._grant_tool_ownership("dyn-5", "u1", "t1", "owner")  # 内部吞异常

    resp = await mgr.call_tool("dyn-5", {}, context={"uid": "u1", "tenant_id": "t1"})
    assert resp["isError"] is True
    assert reached == []


@pytest.mark.asyncio
async def test_visibility_tenant_grants_all_tenant_members(patched_adapter):
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("dyn-6")
    mgr.register_tool(tool, owner_uid="owner-u", tenant_id="t1", visibility="tenant")
    await mgr._grant_tool_ownership("dyn-6", "owner-u", "t1", "tenant")

    # 非 owner 但同租户 → 经 tenant#member 继承可调用
    resp = await mgr.call_tool("dyn-6", {}, context={"uid": "member-u", "tenant_id": "t1"})
    assert resp["isError"] is False
    assert reached == ["ran"]

    # 跨租户 → 拒绝
    resp2 = await mgr.call_tool("dyn-6", {}, context={"uid": "other-u", "tenant_id": "t2"})
    assert resp2["isError"] is True


@pytest.mark.asyncio
async def test_unregister_revokes_owner_relation(patched_adapter):
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, _ = _make_tool("dyn-7")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1", visibility="tenant")
    await mgr._grant_tool_ownership("dyn-7", "u1", "t1", "tenant")
    assert await patched_adapter.authorize("tool", "dyn-7", "u1", action="invoke", tenant_id="t1") is True

    ownership = mgr._tool_ownership["dyn-7"]
    assert mgr.unregister_tool("dyn-7") is True
    assert "dyn-7" not in mgr._managed_tools
    await mgr._revoke_tool_ownership("dyn-7", ownership)
    assert await patched_adapter.authorize("tool", "dyn-7", "u1", action="invoke", tenant_id="t1") is False


@pytest.mark.asyncio
async def test_non_managed_tool_keeps_string_permission_compat(patched_adapter):
    """内置工具 (无 owner_uid) 暂留字符串 permissions 兼容层, 行为不变."""
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("builtin-1", permissions=["admin:all"])
    mgr.register_tool(tool)  # 无 owner → 不纳管

    assert "builtin-1" not in mgr._managed_tools

    # 无匹配权限 → 字符串兼容层拒绝
    resp = await mgr.call_tool("builtin-1", {}, context={"permissions": ["user:read"]})
    assert resp["isError"] is True
    assert reached == []

    # 匹配权限 → 放行
    resp2 = await mgr.call_tool("builtin-1", {}, context={"permissions": ["admin:all"]})
    assert resp2["isError"] is False
    assert reached == ["ran"]


# ── 7.8.8 外部 MCP client 调用纳管工具的 ReBAC 归约通路 ──
@pytest.mark.asyncio
async def test_mcp_client_invokes_tenant_visible_tool_via_tenant_reduction(patched_adapter):
    """外部 mcp_client 主体 (uid=mcp_client:{tenant}) 非 owner/user, 但 caller_tenant
    命中 tool 的 tenant member 关系 → ReBAC 归约放行 (visibility=tenant)."""
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("tenant-tool")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1", visibility="tenant")
    await mgr._grant_tool_ownership("tenant-tool", "u1", "t1", "tenant")

    resp = await mgr.call_tool(
        "tenant-tool", {},
        context={"uid": "mcp_client:t1", "tenant_id": "t1"},
    )
    assert resp["isError"] is False
    assert reached == ["ran"]


@pytest.mark.asyncio
async def test_mcp_client_denied_owner_only_tool(patched_adapter):
    """visibility=owner (最小权限) 的工具对 mcp_client 拒绝 — mcp_client 不是 owner."""
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("owner-tool")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1", visibility="owner")
    await mgr._grant_tool_ownership("owner-tool", "u1", "t1", "owner")

    resp = await mgr.call_tool(
        "owner-tool", {},
        context={"uid": "mcp_client:t1", "tenant_id": "t1"},
    )
    assert resp["isError"] is True
    assert reached == []


@pytest.mark.asyncio
async def test_mcp_client_cross_tenant_denied(patched_adapter):
    """mcp_client 跨租户调用 visibility=tenant 工具 → 归约不命中, fail-close 拒绝."""
    from agentportcore.engine.protocol.mcp_server import MCPServerManager

    mgr = MCPServerManager()
    tool, reached = _make_tool("t1-tool")
    mgr.register_tool(tool, owner_uid="u1", tenant_id="t1", visibility="tenant")
    await mgr._grant_tool_ownership("t1-tool", "u1", "t1", "tenant")

    resp = await mgr.call_tool(
        "t1-tool", {},
        context={"uid": "mcp_client:t2", "tenant_id": "t2"},
    )
    assert resp["isError"] is True
    assert reached == []
