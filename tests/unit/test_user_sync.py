from __future__ import annotations

import types

import pytest

import agentportcore.engine.infrastructure.authz.user_sync as us_mod


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def write_relationships(self, *, writes=None, deletes=None):
        self.calls.append({"writes": writes or [], "deletes": deletes or []})

    async def aclose(self):
        return None


@pytest.fixture
def fake_client(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(us_mod, "_new_client", lambda: fake)
    return fake


def _enable_sync(monkeypatch, enabled: bool = True):
    from agentportcore.engine.config import settings as settings_mod

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_service_shadow_enabled", enabled)
    monkeypatch.setattr(s, "permission_adapter_impl", "authz_service" if enabled else "postgres")


def _relation_of(call) -> tuple[str, str] | None:
    """从 writes[0] 提取 (relation, subject_id)."""
    writes = call.get("writes") or []
    if not writes:
        return None
    rel = writes[0]["relationship"]
    return rel["relation"], rel["subject"]["object"]["objectId"]


def _deleted_relations(call) -> list[str]:
    return [d["relationship"]["relation"] for d in (call.get("deletes") or [])]


@pytest.mark.asyncio
async def test_sync_disabled_does_not_write(fake_client, monkeypatch):
    _enable_sync(monkeypatch, enabled=False)
    await us_mod.sync_user_tenant_membership("u1", "t1", "member")
    assert fake_client.calls == []


@pytest.mark.asyncio
async def test_system_role_not_written_to_spicedb(fake_client, monkeypatch):
    """7.3.10: super_admin/ops/support 不进 SpiceDB, 由 RBAC 入口层判定."""
    _enable_sync(monkeypatch)
    for role in ("super_admin", "ops", "support"):
        await us_mod.sync_user_tenant_membership("u-sys", "t1", role)
    assert fake_client.calls == []


@pytest.mark.asyncio
async def test_product_role_writes_correct_relation(fake_client, monkeypatch):
    _enable_sync(monkeypatch)
    for role, expected in (("owner", "owner"), ("member", "member"), ("viewer", "viewer"), (None, "member")):
        await us_mod.sync_user_tenant_membership("u1", "t1", role)
        call = fake_client.calls[-1]
        assert _relation_of(call) == (expected, "u1")


@pytest.mark.asyncio
async def test_role_change_is_idempotent_deletes_other_relations(fake_client, monkeypatch):
    """角色变更: 先删除该用户在该租户的其它关系, 再写目标关系 (幂等)."""
    _enable_sync(monkeypatch)
    await us_mod.sync_user_tenant_membership("u1", "t1", "viewer")
    call = fake_client.calls[-1]
    assert _relation_of(call) == ("viewer", "u1")
    assert sorted(_deleted_relations(call)) == ["member", "owner"]


@pytest.mark.asyncio
async def test_remove_cleans_all_tenant_relations(fake_client, monkeypatch):
    _enable_sync(monkeypatch)
    await us_mod.remove_user_tenant_membership("u1", "t1")
    call = fake_client.calls[-1]
    assert call["writes"] == []
    assert sorted(_deleted_relations(call)) == ["member", "owner", "viewer"]