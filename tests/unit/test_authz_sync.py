from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from authz_service import sync as sync_mod
from authz_service.sync import (
    _extract_rel_key,
    _key_group_member,
    _key_group_parent,
    _key_resource,
    _key_tenant,
    _reconcile,
)


def _rel(rt: str, rid: str, relation: str, st: str, sid: str) -> dict:
    return {
        "resource": {"objectType": rt, "objectId": rid},
        "relation": relation,
        "subject": {"object": {"objectType": st, "objectId": sid}, "optionalRelation": ""},
    }


def test_extract_rel_key():
    assert _extract_rel_key(_rel("kb", "k1", "viewer", "user", "u1")) == (
        "kb", "k1", "viewer", "user", "u1",
    )


def test_key_resource_filters_structural_edges():
    grant = ("kb", "k1", "viewer", "user", "u1")
    assert _key_resource(grant) == grant
    assert _key_resource(("kb", "k1", "tenant", "tenant", "t1")) is None
    assert _key_resource(("kb", "k1", "agent", "agent", "a1")) is None
    assert _key_resource(("kb", "k1", "project", "project", "p1")) is None
    assert _key_resource(("tenant", "t1", "member", "user", "u1")) is None
    assert _key_resource(("kb", "k1", "viewer", "agent_instance", "a1")) is None


def test_key_tenant():
    assert _key_tenant(("tenant", "t1", "member", "user", "u1")) == ("t1", "member", "u1")
    assert _key_tenant(("tenant", "t1", "tenant", "tenant", "t2")) is None


def test_key_group_parent_and_member():
    assert _key_group_parent(("group", "g1", "parent", "group", "g2")) == ("g1", "g2")
    assert _key_group_parent(("group", "g1", "member", "user", "u1")) is None
    assert _key_group_member(("group", "g1", "member", "user", "u1")) == ("g1", "u1")
    assert _key_group_member(("group", "g1", "parent", "group", "g2")) is None


class _FakeClient:
    def __init__(self, store: dict | None = None):
        self.store: dict[str, list[dict]] = store or {}
        self.writes: list = []
        self.deletes: list = []

    async def write_relationships(self, writes=None, deletes=None):
        if writes:
            self.writes.extend(writes)
        if deletes:
            for d in deletes:
                rel = d["relationship"]
                rt = rel["resource"]["objectType"]
                self.store[rt] = [r for r in self.store.get(rt, []) if r != rel]
            self.deletes.extend(deletes)

    async def read_relationships(self, resource_type, fully_consistent=False):
        return list(self.store.get(resource_type, []))

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_reconcile_deletes_orphans_keeps_structural_edges():
    pg_grant = _rel("kb", "k1", "viewer", "user", "u1")
    orphan = _rel("kb", "k1", "viewer", "user", "ghost")
    structural = _rel("kb", "k1", "tenant", "tenant", "t1")
    client = _FakeClient({"kb": [pg_grant, orphan, structural]})

    pg_keys = {("kb", "k1", "viewer", "user", "u1")}
    deleted = await _reconcile(client, ["kb"], pg_keys, _key_resource)

    assert deleted == 1
    assert client.store["kb"] == [pg_grant, structural]
    assert client.deletes == [{"relationship": orphan}]


@pytest.mark.asyncio
async def test_reconcile_tenant_memberships():
    keep = _rel("tenant", "t1", "member", "user", "u1")
    orphan = _rel("tenant", "t1", "member", "user", "ghost")
    client = _FakeClient({"tenant": [keep, orphan]})

    deleted = await _reconcile(
        client, ["tenant"], {("t1", "member", "u1")}, _key_tenant
    )
    assert deleted == 1
    assert client.store["tenant"] == [keep]


def _make_db_result(rows):
    return SimpleNamespace(all=lambda: list(rows))


@pytest.mark.asyncio
async def test_full_sync_reconciles_orphans_without_touching_structural_edges():
    keep = _rel("kb", "k1", "viewer", "user", "u1")
    orphan = _rel("kb", "k1", "viewer", "user", "ghost")
    structural = _rel("kb", "k1", "tenant", "tenant", "t1")
    client = _FakeClient({"kb": [keep, orphan, structural], "tenant": []})

    fake_db = SimpleNamespace()
    from unittest.mock import AsyncMock

    fake_db.execute = AsyncMock(
        side_effect=[
            _make_db_result([("u1", "t1", "member")]),
            _make_db_result([("kb", "k1", "viewer", "user", "u1")]),
            _make_db_result([]),
            _make_db_result([]),
        ]
    )

    @asynccontextmanager
    async def fake_read_session():
        yield fake_db

    with patch.object(sync_mod, "SpiceDBClient", return_value=client), patch(
        "agentportcore.engine.infrastructure.postgres.database.db_manager.read_session",
        fake_read_session,
    ):
        stats = await sync_mod.full_sync_to_spicedb()

    assert stats["resource_grants"] == 1
    assert stats["deleted_orphans"] == 1
    assert client.store["kb"] == [keep, structural]


@pytest.mark.asyncio
async def test_full_sync_reconcile_failure_does_not_block_writes():
    client = _FakeClient({"kb": []})

    class _BoomClient(_FakeClient):
        async def read_relationships(self, resource_type, fully_consistent=False):
            raise RuntimeError("spicedb read boom")

    boom = _BoomClient({"kb": []})
    fake_db = SimpleNamespace()
    from unittest.mock import AsyncMock

    fake_db.execute = AsyncMock(
        side_effect=[
            _make_db_result([("u1", "t1", "member")]),
            _make_db_result([("kb", "k1", "viewer", "user", "u1")]),
            _make_db_result([]),
            _make_db_result([]),
        ]
    )

    @asynccontextmanager
    async def fake_read_session():
        yield fake_db

    with patch.object(sync_mod, "SpiceDBClient", return_value=boom), patch(
        "agentportcore.engine.infrastructure.postgres.database.db_manager.read_session",
        fake_read_session,
    ):
        stats = await sync_mod.full_sync_to_spicedb()

    assert stats["resource_grants"] == 1
    assert stats["tenant_memberships"] == 1
    assert stats["deleted_orphans"] == 0
    assert len(boom.writes) == 2