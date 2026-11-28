from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


def _fake_read_session(monkeypatch, scalar_rows):
    """mock db_manager.read_session; scalar_rows 按调用顺序返回 scalar_one_or_none() 的值."""
    from agentportcore.engine.infrastructure.postgres import database as db_mod

    result = MagicMock()
    result.scalar_one_or_none = MagicMock(side_effect=scalar_rows)
    fake_db = MagicMock()
    fake_db.execute = AsyncMock(return_value=result)
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=fake_db)
    ctx.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(db_mod.db_manager, "read_session", lambda **kw: ctx)
    return fake_db


def _mock_adapter(monkeypatch, *, allowed: bool = True, exc=None):
    from agentportcore.engine.infrastructure.postgres import permission_adapter

    adapter = MagicMock()
    adapter.authorize = AsyncMock(side_effect=exc) if exc else AsyncMock(return_value=allowed)
    adapter.grant = AsyncMock()
    adapter.filter_readable = AsyncMock(return_value=[])
    monkeypatch.setattr(permission_adapter, "get_permission_adapter", lambda: adapter)
    return adapter


def _set_fail_open(monkeypatch, value: bool):
    from agentportcore.engine.infrastructure.postgres import security_gateway_adapter as sga

    monkeypatch.setattr(sga, "_authz_fail_open", lambda: value)


def _conv(uid="u1", pid=7, thread="t1"):
    return SimpleNamespace(conversation_thread_id=thread, uid=uid, project_id=pid)


def _run(uid="u1", pid=7, run_id="r1"):
    return SimpleNamespace(id=run_id, uid=uid, project_id=pid)


class TestConversationAccessConvergence:
    @pytest.mark.asyncio
    async def test_owner_routes_through_parent_project_port(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(), "t1"])
        adapter = _mock_adapter(monkeypatch, allowed=True)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1", expected_project_id=7)
        assert res.passed is True
        assert res.level == "conversation"
        adapter.authorize.assert_awaited_once_with(
            "project", "7", "u1", action="read", tenant_id="t1"
        )

    @pytest.mark.asyncio
    async def test_not_found_fails_without_port_call(self, monkeypatch):
        _fake_read_session(monkeypatch, [None])
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1")
        assert res.passed is False
        assert res.details["reason"] == "conversation_not_found"
        adapter.authorize.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_project_mismatch_fails_without_port_call(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(pid=7)])
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1", expected_project_id=9)
        assert res.passed is False
        assert res.details["reason"] == "conversation_project_mismatch"
        adapter.authorize.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_non_owner_fails_before_port(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(uid="u2")])
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1", expected_project_id=7)
        assert res.passed is False
        assert res.details["reason"] == "conversation_forbidden"
        adapter.authorize.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_port_deny_is_fail_close(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(), "t1"])
        _mock_adapter(monkeypatch, allowed=False)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1", expected_project_id=7)
        assert res.passed is False
        assert res.details["reason"] == "conversation_not_authorized"

    @pytest.mark.asyncio
    async def test_port_error_prod_fail_close(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(), "t1"])
        _set_fail_open(monkeypatch, False)
        _mock_adapter(monkeypatch, exc=RuntimeError("authz down"))
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1", expected_project_id=7)
        assert res.passed is False
        assert res.details["reason"] == "conversation_authorize_failed"

    @pytest.mark.asyncio
    async def test_port_error_dev_fail_open_degrades(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(), "t1"])
        _set_fail_open(monkeypatch, True)
        _mock_adapter(monkeypatch, exc=RuntimeError("authz down"))
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1", expected_project_id=7)
        assert res.passed is True
        assert res.details.get("authz") == "degraded"

    @pytest.mark.asyncio
    async def test_no_parent_project_degrades_without_port(self, monkeypatch):
        _fake_read_session(monkeypatch, [_conv(pid=None)])
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_conversation_access,
        )

        res = await verify_conversation_access("u1", "t1")
        assert res.passed is True
        assert res.details.get("reason") == "no_parent_project"
        adapter.authorize.assert_not_awaited()


class TestRunAccessConvergence:
    @pytest.mark.asyncio
    async def test_owner_routes_through_parent_project_port(self, monkeypatch):
        _fake_read_session(monkeypatch, [_run(), "t1"])
        adapter = _mock_adapter(monkeypatch, allowed=True)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_run_access,
        )

        res = await verify_run_access("u1", "r1", expected_project_id=7)
        assert res.passed is True
        adapter.authorize.assert_awaited_once_with(
            "project", "7", "u1", action="read", tenant_id="t1"
        )

    @pytest.mark.asyncio
    async def test_run_id_dashes_stripped_before_lookup(self, monkeypatch):
        _fake_read_session(monkeypatch, [_run(run_id="r1abc"), "t1"])
        _mock_adapter(monkeypatch, allowed=True)
        from agentportcore.engine.infrastructure.postgres import security_gateway_adapter as sga

        res = await sga.verify_run_access("u1", "r1-ab-c", expected_project_id=7)
        assert res.passed is True

    @pytest.mark.asyncio
    async def test_non_owner_fails_before_port(self, monkeypatch):
        _fake_read_session(monkeypatch, [_run(uid="u2")])
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_run_access,
        )

        res = await verify_run_access("u1", "r1", expected_project_id=7)
        assert res.passed is False
        assert res.details["reason"] == "run_forbidden"
        adapter.authorize.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_port_deny_is_fail_close(self, monkeypatch):
        _fake_read_session(monkeypatch, [_run(), "t1"])
        _mock_adapter(monkeypatch, allowed=False)
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_run_access,
        )

        res = await verify_run_access("u1", "r1", expected_project_id=7)
        assert res.passed is False
        assert res.details["reason"] == "run_not_authorized"


class TestFourLayerGateWiring:
    @pytest.mark.asyncio
    async def test_project_id_propagated_to_conversation_and_run_layers(self, monkeypatch):
        from agentportcore.engine.infrastructure.postgres import security_gateway_adapter as sga

        user = AsyncMock(return_value=sga.SecurityResult(passed=True, level="user"))
        project = AsyncMock(return_value=sga.SecurityResult(passed=True, level="project"))
        conv = AsyncMock(return_value=sga.SecurityResult(passed=True, level="conversation"))
        run = AsyncMock(return_value=sga.SecurityResult(passed=True, level="run"))
        monkeypatch.setattr(sga, "verify_user_access", user)
        monkeypatch.setattr(sga, "verify_project_access", project)
        monkeypatch.setattr(sga, "verify_conversation_access", conv)
        monkeypatch.setattr(sga, "verify_run_access", run)

        res = await sga.verify_four_layer_gate(
            "u1", project_id=7, thread_id="t1", run_id="r1"
        )
        assert res.passed is True
        project.assert_awaited_once_with("u1", 7)
        conv.assert_awaited_once_with("u1", "t1", expected_project_id=7)
        run.assert_awaited_once_with("u1", "r1", expected_project_id=7)