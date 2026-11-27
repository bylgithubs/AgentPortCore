from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException


def _mock_settings(monkeypatch, trusted_uids: list[str] | None = None):

    fake = MagicMock()
    fake.knowledge_trusted_uids = trusted_uids or []
    monkeypatch.setattr("agentportcore.engine.server.deps.knowledge_auth._is_trusted", AsyncMock(return_value=False))
    return fake


def _mock_acl_adapter(monkeypatch, authorize_results=None, filter_results=None):
    from agentportcore.engine.infrastructure.postgres import permission_adapter

    adapter = MagicMock()
    adapter.authorize = AsyncMock(side_effect=authorize_results or [])
    adapter.filter_readable = AsyncMock(return_value=filter_results or [])
    monkeypatch.setattr(permission_adapter, "get_permission_adapter", lambda: adapter)
    return adapter


def _setup_trusted(monkeypatch):
    from agentportcore.engine.server.deps import knowledge_auth as ka

    monkeypatch.setattr(ka, "_is_trusted", AsyncMock(return_value=True))


def _setup_untrusted(monkeypatch):
    from agentportcore.engine.server.deps import knowledge_auth as ka

    monkeypatch.setattr(ka, "_is_trusted", AsyncMock(return_value=False))


class TestKnowledgeAuth:
    @pytest.mark.asyncio
    async def test_default_user_bypasses_all_checks(self, monkeypatch):
        _setup_trusted(monkeypatch)
        from agentportcore.engine.server.deps.knowledge_auth import (
            batch_check_kb_access,
            filter_kbs_by_access,
            require_kb_access,
        )

        await require_kb_access("any-kb", "default-user")
        filtered = await filter_kbs_by_access(["kb1", "kb2", "kb3"], "default-user")
        assert filtered == ["kb1", "kb2", "kb3"]
        checked = await batch_check_kb_access(["kb1", "kb2"], "default-user")
        assert checked == {"kb1": True, "kb2": True}

    @pytest.mark.asyncio
    async def test_require_kb_access_as_owner(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _mock_acl_adapter(monkeypatch, authorize_results=[True])
        from agentportcore.engine.server.deps import knowledge_auth as ka

        await ka.require_kb_access("kb1", "owner-uid")

    @pytest.mark.asyncio
    async def test_require_kb_access_as_editor(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _mock_acl_adapter(monkeypatch, authorize_results=[True, True, False])
        from agentportcore.engine.server.deps import knowledge_auth as ka

        await ka.require_kb_access("kb1", "editor-uid")
        await ka.require_kb_access("kb1", "editor-uid", capability="write")
        with pytest.raises(HTTPException) as exc:
            await ka.require_kb_access("kb1", "editor-uid", capability="admin")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_require_kb_access_as_viewer(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _mock_acl_adapter(monkeypatch, authorize_results=[True, False])
        from agentportcore.engine.server.deps import knowledge_auth as ka

        await ka.require_kb_access("kb1", "viewer-uid", capability="read")
        with pytest.raises(HTTPException):
            await ka.require_kb_access("kb1", "viewer-uid", capability="write")

    @pytest.mark.asyncio
    async def test_require_kb_access_no_permission(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _mock_acl_adapter(monkeypatch, authorize_results=[False])
        from agentportcore.engine.server.deps import knowledge_auth as ka

        with pytest.raises(HTTPException) as exc:
            await ka.require_kb_access("kb1", "random-uid")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_filter_kbs_by_access_bulk(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        adapter = _mock_acl_adapter(monkeypatch, filter_results=["kb1", "kb3", "kb4"])

        from agentportcore.engine.server.deps.knowledge_auth import filter_kbs_by_access

        result = await filter_kbs_by_access(["kb1", "kb2", "kb3", "kb4", "kb5"], uid="u1", capability="read")
        assert "kb1" in result
        assert "kb2" not in result
        assert "kb3" in result
        assert "kb4" in result
        assert "kb5" not in result

        adapter.filter_readable.assert_called_once_with(
            "kb", ["kb1", "kb2", "kb3", "kb4", "kb5"], "u1", action="read", tenant_id=""
        )

    @pytest.mark.asyncio
    async def test_filter_kbs_by_access_empty_input(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        from agentportcore.engine.server.deps.knowledge_auth import filter_kbs_by_access

        result = await filter_kbs_by_access([], uid="u1")
        assert result == []

    @pytest.mark.asyncio
    async def test_batch_check_kb_access_all_owner(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _mock_acl_adapter(monkeypatch, authorize_results=[True, True, True])

        from agentportcore.engine.server.deps.knowledge_auth import batch_check_kb_access

        result = await batch_check_kb_access(["k1", "k2", "k3"], "me")
        assert result == {"k1": True, "k2": True, "k3": True}

    @pytest.mark.asyncio
    async def test_batch_check_kb_access_mixed_roles(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _mock_acl_adapter(
            monkeypatch,
            authorize_results=[False, True, True, False, True, False],
        )

        from agentportcore.engine.server.deps.knowledge_auth import batch_check_kb_access

        result = await batch_check_kb_access(["k1", "k2", "k3"], "target_user", capability="read")
        assert result == {"k1": False, "k2": True, "k3": True}

        result_write = await batch_check_kb_access(["k1", "k2", "k3"], "target_user", capability="write")
        assert result_write == {"k1": False, "k2": True, "k3": False}

    @pytest.mark.asyncio
    async def test_batch_check_kb_access_empty(self, monkeypatch):
        from agentportcore.engine.server.deps.knowledge_auth import batch_check_kb_access

        result = await batch_check_kb_access([], "u1")
        assert result == {}