from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest


def _wire_db(monkeypatch, existing_group_ids: dict | None = None):
    """mock db_manager.session, 记录 add / execute 调用; existing_group_ids 映射 external_id -> group_id."""
    from agentportcore.engine.infrastructure.postgres import database as db_mod

    existing = existing_group_ids or {}

    class _Result:
        def __init__(self, val):
            self._val = val

        def first(self):
            return self._val

    class FakeDB:
        def __init__(self):
            self.adds: list = []
            self.executes: list = []

        async def execute(self, stmt):
            self.executes.append(stmt)
            name = type(stmt).__name__
            if name == "Select":
                # 模拟按 external_id 查 Group: 命中返回 (group_id,)
                return _Result((existing["__matched__"],) if existing.get("__matched__") else None)
            return _Result(None)

        def add(self, obj):
            self.adds.append(obj)

    fake_db = FakeDB()
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=fake_db)
    ctx.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(db_mod.db_manager, "session", lambda **kw: ctx)
    return fake_db


def _count_inserts(fake_db, table) -> int:
    from sqlalchemy.dialects import postgresql

    n = 0
    for stmt in fake_db.executes:
        compiled = stmt.compile(dialect=postgresql.dialect())
        if table in str(compiled) and type(stmt).__name__ == "Insert":
            n += 1
    return n


@pytest.mark.asyncio
async def test_sync_group_membership_creates_missing_groups_and_members(monkeypatch):
    from agentportcore.engine.infrastructure.authz import user_sync

    fake_db = _wire_db(monkeypatch)
    await user_sync.sync_user_group_membership("u1", "t1", ["g-eng", "g-ops"])

    group_adds = [a for a in fake_db.adds if type(a).__name__ == "Group"]
    assert len(group_adds) == 2
    assert {g.external_id for g in group_adds} == {"g-eng", "g-ops"}
    assert {g.tenant_id for g in group_adds} == {"t1"}
    assert _count_inserts(fake_db, "group_members") == 2


@pytest.mark.asyncio
async def test_sync_group_membership_reuses_existing_group(monkeypatch):
    from agentportcore.engine.infrastructure.authz import user_sync

    fake_db = _wire_db(monkeypatch)
    # 让 select 始终命中已存在的 group
    class _Result:
        def __init__(self, val):
            self._val = val

        def first(self):
            return self._val

    async def _execute_select_hit(stmt):
        fake_db.executes.append(stmt)
        if type(stmt).__name__ == "Select":
            return _Result(("existing-gid",))
        return _Result(None)

    fake_db.execute = _execute_select_hit  # type: ignore[assignment]
    await user_sync.sync_user_group_membership("u1", "t1", ["g-eng"])

    group_adds = [a for a in fake_db.adds if type(a).__name__ == "Group"]
    assert group_adds == []
    assert _count_inserts(fake_db, "group_members") == 1


@pytest.mark.asyncio
async def test_sync_group_membership_noop_when_no_groups(monkeypatch):
    from agentportcore.engine.infrastructure.authz import user_sync

    fake_db = _wire_db(monkeypatch)
    await user_sync.sync_user_group_membership("u1", "t1", None)
    await user_sync.sync_user_group_membership("u1", "t1", [])
    await user_sync.sync_user_group_membership("", "t1", ["g1"])
    await user_sync.sync_user_group_membership("u1", None, ["g1"])
    assert fake_db.adds == []
    assert fake_db.executes == []


@pytest.mark.asyncio
async def test_sync_group_membership_swallows_db_errors(monkeypatch):
    from agentportcore.engine.infrastructure.postgres import database as db_mod
    from agentportcore.engine.infrastructure.authz import user_sync

    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(side_effect=RuntimeError("db down"))
    ctx.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(db_mod.db_manager, "session", lambda **kw: ctx)

    # 异常仅告警, 不抛
    await user_sync.sync_user_group_membership("u1", "t1", ["g-eng"])