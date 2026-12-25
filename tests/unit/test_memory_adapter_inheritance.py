"""P1: InMemoryPermissionAdapter 继承口径测试 (组祖先链 + project→kb).

补齐 memory 适配器的继承逻辑后, 用零依赖单测覆盖原 PG 适配器才有的场景,
消除 "memory 不支持继承导致测试盲区" 的痛点.
"""
from __future__ import annotations

import pytest

from agentportcore.engine.infrastructure.authz.memory_adapter import InMemoryPermissionAdapter


@pytest.fixture
def mem() -> InMemoryPermissionAdapter:
    return InMemoryPermissionAdapter()


@pytest.mark.asyncio
async def test_group_ancestor_chain_inherits_permission(mem: InMemoryPermissionAdapter):
    """授予父组权限, 子组成员应继承可见 (递归祖先链)."""
    mem.set_group_parent("child_group", "parent_group")
    await mem.grant("kb", "kb1", "group", "parent_group", "viewer", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1", group_ids=["child_group"]) is True
    assert await mem.authorize("kb", "kb1", "u1", action="delete", tenant_id="t1", group_ids=["child_group"]) is False


@pytest.mark.asyncio
async def test_direct_group_still_matches(mem: InMemoryPermissionAdapter):
    """直属组授权仍生效 (非仅祖先链)."""
    await mem.grant("kb", "kb1", "group", "my_group", "member", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1", group_ids=["my_group"]) is True
    assert await mem.authorize("kb", "kb1", "u1", action="write", tenant_id="t1", group_ids=["my_group"]) is True


@pytest.mark.asyncio
async def test_unrelated_group_denied(mem: InMemoryPermissionAdapter):
    """用户所在组与资源授权组无关时拒绝."""
    await mem.grant("kb", "kb1", "group", "other_group", "viewer", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1", group_ids=["my_group"]) is False


@pytest.mark.asyncio
async def test_project_to_kb_inheritance(mem: InMemoryPermissionAdapter):
    """授予 project 权限, 其归属 kb 应继承 (project→kb)."""
    mem.set_kb_project("kb1", "proj1")
    await mem.grant("project", "proj1", "user", "u1", "member", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1") is True
    assert await mem.authorize("kb", "kb1", "u1", action="write", tenant_id="t1") is True
    assert await mem.authorize("kb", "kb1", "u1", action="delete", tenant_id="t1") is False


@pytest.mark.asyncio
async def test_kb_without_project_not_inherited(mem: InMemoryPermissionAdapter):
    """kb 未归属 project 时, project 授权不影响它."""
    mem.set_kb_project("kb1", "proj1")
    await mem.grant("project", "proj2", "user", "u1", "owner", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1") is False


@pytest.mark.asyncio
async def test_project_inheritance_via_group_ancestor(mem: InMemoryPermissionAdapter):
    """project 授权给父组, 子组成员通过 project→kb 继承可读 kb."""
    mem.set_group_parent("child", "parent")
    mem.set_kb_project("kb1", "proj1")
    await mem.grant("project", "proj1", "group", "parent", "viewer", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1", group_ids=["child"]) is True


@pytest.mark.asyncio
async def test_group_ancestor_ring_no_infinite_loop(mem: InMemoryPermissionAdapter):
    """组树成环 (A→B→A) 时不死循环, 带环检测."""
    mem.set_group_parent("a", "b")
    mem.set_group_parent("b", "a")
    await mem.grant("kb", "kb1", "group", "a", "viewer", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="read", tenant_id="t1", group_ids=["a"]) is True


@pytest.mark.asyncio
async def test_roles_aggregate_direct_and_inherited(mem: InMemoryPermissionAdapter):
    """直接授权角色与继承角色聚合, 任一满足动作即放行."""
    mem.set_kb_project("kb1", "proj1")
    await mem.grant("kb", "kb1", "user", "u1", "viewer", tenant_id="t1")
    await mem.grant("project", "proj1", "user", "u1", "member", tenant_id="t1")
    assert await mem.authorize("kb", "kb1", "u1", action="write", tenant_id="t1") is True


@pytest.mark.asyncio
async def test_filter_readable_respects_inheritance(mem: InMemoryPermissionAdapter):
    """filter_readable 也走继承逻辑 (逐个调 authorize)."""
    mem.set_kb_project("kb_inherit", "proj1")
    await mem.grant("project", "proj1", "user", "u1", "viewer", tenant_id="t1")
    await mem.grant("kb", "kb_direct", "user", "u1", "viewer", tenant_id="t1")
    result = await mem.filter_readable("kb", ["kb_inherit", "kb_direct", "kb_other"], "u1", tenant_id="t1")
    assert set(result) == {"kb_inherit", "kb_direct"}