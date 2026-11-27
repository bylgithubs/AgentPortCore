from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "engine" / "src"))

from agentportcore.engine.infrastructure.authz.memory_adapter import InMemoryPermissionAdapter


# ── 7.3.2 schema 对齐: sandbox 资源 owner→execute / member→execute / viewer 拒绝 ──
@pytest.mark.asyncio
async def test_sandbox_role_matrix_executes_for_owner_and_member():
    ad = InMemoryPermissionAdapter()
    sid = "sess-1"
    await ad.grant("sandbox", sid, "user", "owner-u", "owner", tenant_id="t1")
    await ad.grant("sandbox", sid, "user", "member-u", "member", tenant_id="t1")
    await ad.grant("sandbox", sid, "user", "viewer-u", "viewer", tenant_id="t1")

    assert await ad.authorize("sandbox", sid, "owner-u", action="execute", tenant_id="t1") is True
    assert await ad.authorize("sandbox", sid, "owner-u", action="manage", tenant_id="t1") is True
    assert await ad.authorize("sandbox", sid, "member-u", action="execute", tenant_id="t1") is True
    assert await ad.authorize("sandbox", sid, "viewer-u", action="execute", tenant_id="t1") is False
    assert await ad.authorize("sandbox", sid, "stranger-u", action="execute", tenant_id="t1") is False
    # sandbox owner 不含 read (矩阵仅 execute/manage), 与 schema 声明一致
    assert await ad.authorize("sandbox", sid, "owner-u", action="read", tenant_id="t1") is False


@pytest.mark.asyncio
async def test_tool_role_matrix_invokes_for_owner():
    """schema 对齐兜底: tool/skill 等资源 owner→invoke 同样生效."""
    ad = InMemoryPermissionAdapter()
    await ad.grant("tool", "tool-1", "user", "u1", "owner", tenant_id="t1")
    assert await ad.authorize("tool", "tool-1", "u1", action="invoke", tenant_id="t1") is True
    assert await ad.authorize("tool", "tool-1", "u1", action="read", tenant_id="t1") is False


# ── 7.12 SandboxManager 所有权校验 ──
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


@pytest.fixture
def manager():
    from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

    mgr = SandboxManager(auto_cleanup=False, start_cleanup_loop=False)
    yield mgr
    import asyncio

    try:
        asyncio.get_event_loop().run_until_complete(mgr.destroy_all())
    except Exception:
        pass


@pytest.mark.asyncio
async def test_acquire_grants_owner_and_execute_checked_enforces_ownership(patched_adapter, manager):
    adapter = patched_adapter
    session = await manager.acquire("owner-u", "thread-1", tenant_id="t1")
    sid = session.session_id

    # acquire 已写入 owner 关系
    assert await adapter.authorize("sandbox", sid, "owner-u", action="execute", tenant_id="t1") is True

    executed: list[str] = []

    async def _fake_exec(command, timeout=None, **kwargs):
        executed.append(command)
        return (0, "ok", "")

    session.execute = _fake_exec  # type: ignore[assignment]

    # owner 可执行
    rc, out, err = await manager.execute_checked(
        sid, "echo hi", timeout=5, caller_uid="owner-u", caller_tenant="t1"
    )
    assert rc == 0
    assert executed == ["echo hi"]

    # 非 owner 被拒绝 (fail-close), 且未触达底层执行
    with pytest.raises(PermissionError):
        await manager.execute_checked(
            sid, "rm -rf /", timeout=5, caller_uid="attacker-u", caller_tenant="t1"
        )
    assert executed == ["echo hi"]


@pytest.mark.asyncio
async def test_execute_full_path_denies_non_owner(patched_adapter, manager):
    session = await manager.acquire("owner-u", "thread-2", tenant_id="t1")
    sid = session.session_id

    async def _fake_exec(command, timeout=None, **kwargs):
        return (0, "should-not-run", "")

    session.execute = _fake_exec  # type: ignore[assignment]

    with pytest.raises(PermissionError):
        await manager.execute(
            sid, "echo hi", timeout=5, caller_uid="attacker-u", caller_tenant="t1"
        )


@pytest.mark.asyncio
async def test_execute_checked_fail_close_on_adapter_error(monkeypatch, manager):
    from agentportcore.engine.infrastructure.postgres import permission_adapter as pa_mod

    monkeypatch.setattr(pa_mod, "get_permission_adapter", lambda: _BoomAdapter())

    session = await manager.acquire("owner-u", "thread-3", tenant_id="t1")
    sid = session.session_id

    reached: list[bool] = []

    async def _fake_exec(command, timeout=None, **kwargs):
        reached.append(True)
        return (0, "ok", "")

    session.execute = _fake_exec  # type: ignore[assignment]

    with pytest.raises(PermissionError):
        await manager.execute_checked(
            sid, "echo hi", timeout=5, caller_uid="owner-u", caller_tenant="t1"
        )
    assert reached == []


@pytest.mark.asyncio
async def test_destroy_revokes_owner_relation(patched_adapter, manager):
    adapter = patched_adapter
    session = await manager.acquire("owner-u", "thread-4", tenant_id="t1")
    sid = session.session_id
    assert await adapter.authorize("sandbox", sid, "owner-u", action="execute", tenant_id="t1") is True

    await manager.destroy(sid)
    assert await adapter.authorize("sandbox", sid, "owner-u", action="execute", tenant_id="t1") is False


@pytest.mark.asyncio
async def test_execute_denied_without_caller_in_prod(monkeypatch, manager):
    """7.12 fail-close: prod 环境无 caller_uid → 拒绝, 不触达底层执行."""
    from agentportcore.engine.config.settings import get_settings as _real_get_settings

    monkeypatch.setattr(_real_get_settings(), "app_env", "prod")

    session = await manager.acquire("owner-u", "thread-prod", tenant_id="t1")
    sid = session.session_id
    reached: list[bool] = []

    async def _fake_exec(command, timeout=None, **kwargs):
        reached.append(True)
        return (0, "ok", "")

    session.execute = _fake_exec  # type: ignore[assignment]

    with pytest.raises(PermissionError):
        await manager.execute(sid, "echo hi", timeout=5, caller_uid="", caller_tenant="t1")
    assert reached == []


@pytest.mark.asyncio
async def test_execute_allowed_without_caller_in_dev(monkeypatch, patched_adapter, manager):
    """7.12 dev 降级: dev/local/test 环境无 caller_uid 放行 (向后兼容内部脚本)."""
    from agentportcore.engine.config.settings import get_settings as _real_get_settings

    monkeypatch.setattr(_real_get_settings(), "app_env", "dev")

    session = await manager.acquire("owner-u", "thread-dev", tenant_id="t1")
    sid = session.session_id
    executed: list[str] = []

    async def _fake_exec(command, timeout=None, **kwargs):
        executed.append(command)
        return (0, "ok", "")

    session.execute = _fake_exec  # type: ignore[assignment]

    rc, out, err = await manager.execute_checked(
        sid, "echo hi", timeout=5, caller_uid="", caller_tenant="t1"
    )
    assert rc == 0
    assert executed == ["echo hi"]
