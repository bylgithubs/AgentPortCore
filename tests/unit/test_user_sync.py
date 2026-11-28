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


def _rel(rtype: str, rid: str, relation: str, uid: str) -> dict:
    return {
        "resource": {"objectType": rtype, "objectId": rid},
        "relation": relation,
        "subject": {"object": {"objectType": "user", "objectId": uid}},
    }


class _FakePurgeClient:
    def __init__(self, rels_by_type: dict[str, list[dict]], fail_types: set[str] | None = None):
        self.rels_by_type = rels_by_type
        self.fail_types = fail_types or set()
        self.read_calls: list[str] = []
        self.write_calls: list[dict] = []

    async def read_relationships(self, resource_type, resource_id=None, subject_type=None, subject_id=None, **kwargs):
        self.read_calls.append(resource_type)
        if resource_type in self.fail_types:
            raise RuntimeError("boom")
        return list(self.rels_by_type.get(resource_type, []))

    async def write_relationships(self, *, writes=None, deletes=None):
        self.write_calls.append({"writes": writes or [], "deletes": deletes or []})

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_purge_disabled_does_nothing(monkeypatch):
    _enable_sync(monkeypatch, enabled=False)
    fake = _FakePurgeClient({})
    monkeypatch.setattr(us_mod, "_new_client", lambda: fake)
    await us_mod.purge_user_relationships("u1")
    assert fake.read_calls == []
    assert fake.write_calls == []


@pytest.mark.asyncio
async def test_purge_reads_all_resource_types_and_deletes_every_relationship(monkeypatch):
    from agentportcore.engine.infrastructure.authz.schema import SPICEDB_RESOURCE_TYPES

    _enable_sync(monkeypatch)
    rels = {
        "tenant": [_rel("tenant", "t1", "member", "u1")],
        "kb": [_rel("kb", "k1", "owner", "u1"), _rel("kb", "k2", "viewer", "u1")],
        "tool": [_rel("tool", "t1", "owner", "u1")],
    }
    fake = _FakePurgeClient(rels)
    monkeypatch.setattr(us_mod, "_new_client", lambda: fake)
    await us_mod.purge_user_relationships("u1")

    # 遍历全部 SpiceDB 已定义资源类型 (含空结果的); system 走 RBAC 不进 SpiceDB, 不在此列
    assert set(fake.read_calls) == set(SPICEDB_RESOURCE_TYPES)
    assert "system" not in fake.read_calls
    # 唯一一次写, 删除所有读到的关系 (wrap 为 {"relationship": rel})
    assert len(fake.write_calls) == 1
    deleted = fake.write_calls[0]["deletes"]
    assert fake.write_calls[0]["writes"] == []
    assert len(deleted) == 4
    deleted_rels = [d["relationship"] for d in deleted]
    for expected in (
        _rel("tenant", "t1", "member", "u1"),
        _rel("kb", "k1", "owner", "u1"),
        _rel("kb", "k2", "viewer", "u1"),
        _rel("tool", "t1", "owner", "u1"),
    ):
        assert expected in deleted_rels


@pytest.mark.asyncio
async def test_purge_no_relationships_skips_write(monkeypatch):
    _enable_sync(monkeypatch)
    fake = _FakePurgeClient({})
    monkeypatch.setattr(us_mod, "_new_client", lambda: fake)
    await us_mod.purge_user_relationships("u1")
    assert fake.write_calls == []


@pytest.mark.asyncio
async def test_purge_read_failure_one_type_does_not_block_others(monkeypatch):
    _enable_sync(monkeypatch)
    rels = {"kb": [_rel("kb", "k1", "owner", "u1")]}
    fake = _FakePurgeClient(rels, fail_types={"project"})
    monkeypatch.setattr(us_mod, "_new_client", lambda: fake)
    await us_mod.purge_user_relationships("u1")
    # project 读失败被吞掉, kb 的关系仍被删除
    assert len(fake.write_calls) == 1
    assert fake.write_calls[0]["deletes"] == [{"relationship": _rel("kb", "k1", "owner", "u1")}]