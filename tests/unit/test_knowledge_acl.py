from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException


def _mock_settings(monkeypatch, trusted_uids: list[str] | None = None):

    fake = MagicMock()
    fake.internal_service_uids = trusted_uids or []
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
            "kb", ["kb1", "kb2", "kb3", "kb4", "kb5"], "u1", action="read", tenant_id="", group_ids=[]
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


class TestInternalServiceBypass:
    """7.7.3/7.7.7 内部服务账号绕过: scope 白名单 + 审计 + fail-close 收紧。"""

    @pytest.mark.asyncio
    async def test_internal_service_uid_read_bypasses_and_audits(self, monkeypatch):
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger
        from agentportcore.engine.server.deps.knowledge_auth import _is_trusted

        settings = get_settings()
        monkeypatch.setattr(settings, "internal_service_uids", ["svc-1"])
        monkeypatch.setattr(settings, "internal_service_allowed_capabilities", ["read"])
        before = len(audit_logger.list(action="internal_service_bypass"))

        ok = await _is_trusted("svc-1", "read", "kb-42")
        assert ok is True

        after = audit_logger.list(action="internal_service_bypass")
        assert len(after) == before + 1
        ev = after[-1]
        assert ev.actor_id == "svc-1"
        assert ev.is_security_event is True
        assert ev.metadata.get("capability") == "read"

    @pytest.mark.asyncio
    async def test_internal_service_uid_write_not_allowed_fail_close(self, monkeypatch):
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger
        from agentportcore.engine.server.deps.knowledge_auth import _is_trusted

        settings = get_settings()
        monkeypatch.setattr(settings, "internal_service_uids", ["svc-1"])
        monkeypatch.setattr(settings, "internal_service_allowed_capabilities", ["read"])
        before = len(audit_logger.list(action="internal_service_bypass"))

        ok = await _is_trusted("svc-1", "write", "kb-42")
        assert ok is False
        assert len(audit_logger.list(action="internal_service_bypass")) == before

    @pytest.mark.asyncio
    async def test_non_internal_uid_never_bypasses(self, monkeypatch):
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.server.deps.knowledge_auth import _is_trusted

        settings = get_settings()
        monkeypatch.setattr(settings, "internal_service_uids", ["svc-1"])
        monkeypatch.setattr(settings, "internal_service_allowed_capabilities", ["read", "write"])
        assert await _is_trusted("random-user", "read", "kb-1") is False

    @pytest.mark.asyncio
    async def test_empty_whitelist_never_bypasses(self, monkeypatch):
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.server.deps.knowledge_auth import _is_trusted

        settings = get_settings()
        monkeypatch.setattr(settings, "internal_service_uids", [])
        monkeypatch.setattr(settings, "internal_service_allowed_capabilities", ["read", "write", "admin"])
        assert await _is_trusted("svc-1", "read", "kb-1") is False


class TestListKbsPortRouting:
    """7.5.4: list_kbs 的共享/继承可见性必须走 PermissionPort，不再直连 ResourcePermission 表。"""

    @staticmethod
    def _wire(monkeypatch, all_rows, shared_ids):
        from agentportcore.engine.infrastructure.postgres import permission_adapter
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.knowledge.services import kb_service as kb_svc_mod

        adapter = MagicMock()
        adapter.filter_readable = AsyncMock(return_value=list(shared_ids))
        monkeypatch.setattr(permission_adapter, "get_permission_adapter", lambda: adapter)

        class _FakeKB:
            def __init__(self, kid, uid):
                self.id = kid
                self.uid = uid

        rows = [_FakeKB(kid, uid) for kid, uid in all_rows]

        tenant_result = MagicMock()
        tenant_result.scalar_one_or_none = MagicMock(return_value="t1")
        kbs_result = MagicMock()
        kbs_result.scalars.return_value.all.return_value = rows

        mock_db = MagicMock()
        mock_db.execute = AsyncMock(side_effect=[tenant_result, kbs_result])
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_db)
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        monkeypatch.setattr(db_manager, "read_session", lambda **kw: mock_ctx)
        monkeypatch.setattr(kb_svc_mod, "kb_model_to_domain", lambda m: m.id)
        return adapter, kb_svc_mod

    @pytest.mark.asyncio
    async def test_owner_kb_always_visible_and_shared_filtered_by_port(self, monkeypatch):
        adapter, kb_svc_mod = self._wire(
            monkeypatch,
            all_rows=[("kb-owner", "u1"), ("kb-shared", "other"), ("kb-hidden", "other")],
            shared_ids=["kb-shared"],
        )

        svc = kb_svc_mod.KnowledgeBaseService()
        result = await svc.list_kbs(uid="u1")

        assert set(result) == {"kb-owner", "kb-shared"}
        adapter.filter_readable.assert_called_once_with(
            "kb", ["kb-shared", "kb-hidden"], "u1", tenant_id="t1", group_ids=[]
        )

    @pytest.mark.asyncio
    async def test_list_kbs_empty_when_no_rows_and_port_not_called(self, monkeypatch):
        adapter, kb_svc_mod = self._wire(monkeypatch, all_rows=[], shared_ids=[])

        svc = kb_svc_mod.KnowledgeBaseService()
        result = await svc.list_kbs(uid="u1")

        assert result == []
        adapter.filter_readable.assert_not_called()

    @pytest.mark.asyncio
    async def test_list_kbs_returns_all_when_everything_owned(self, monkeypatch):
        adapter, kb_svc_mod = self._wire(
            monkeypatch,
            all_rows=[("kb-a", "u1"), ("kb-b", "u1")],
            shared_ids=[],
        )

        svc = kb_svc_mod.KnowledgeBaseService()
        result = await svc.list_kbs(uid="u1")

        assert set(result) == {"kb-a", "kb-b"}
        adapter.filter_readable.assert_not_called()