from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException


def _setup_untrusted(monkeypatch):
    from agentportcore.engine.server.deps import object_auth as oa

    monkeypatch.setattr(oa, "_is_trusted_minio", AsyncMock(return_value=False))


def _setup_trusted(monkeypatch):
    from agentportcore.engine.server.deps import object_auth as oa

    monkeypatch.setattr(oa, "_is_trusted_minio", AsyncMock(return_value=True))


def _resolve_identity(monkeypatch, tenant_id: str = "t1", group_ids: list[str] | None = None):
    from agentportcore.engine.server.deps import knowledge_auth as ka

    monkeypatch.setattr(ka, "_resolve_user_tenant", AsyncMock(return_value=tenant_id))
    monkeypatch.setattr(ka, "_resolve_user_group_ids", AsyncMock(return_value=group_ids or []))


def _mock_adapter(monkeypatch, authorize_results=None, filter_results=None):
    from agentportcore.engine.infrastructure.postgres import permission_adapter

    adapter = MagicMock()
    adapter.authorize = AsyncMock(side_effect=authorize_results or [])
    adapter.filter_readable = AsyncMock(return_value=filter_results or [])
    adapter.grant = AsyncMock()
    monkeypatch.setattr(permission_adapter, "get_permission_adapter", lambda: adapter)
    return adapter


class TestPrefixChainAndResourceId:
    def test_prefix_chain_returns_ancestors_in_order(self):
        from agentportcore.engine.server.deps.object_auth import prefix_chain

        assert prefix_chain("uploads/general/20261128/a.png") == [
            "uploads/general/20261128",
            "uploads/general",
            "uploads",
        ]

    def test_prefix_chain_top_level_key_empty(self):
        from agentportcore.engine.server.deps.object_auth import prefix_chain

        assert prefix_chain("a.png") == []
        assert prefix_chain("") == []
        assert prefix_chain("/a/b/c.png") == ["a/b", "a"]

    def test_minio_resource_id_format_strips_slashes(self):
        from agentportcore.engine.server.deps.object_auth import minio_resource_id

        assert minio_resource_id("mm", "uploads/general/") == "mm/uploads/general"
        assert minio_resource_id("mm", "/uploads/") == "mm/uploads"
        assert minio_resource_id("mm", "") == "mm/"


class TestRequireMinioAccessFailClose:
    @pytest.mark.asyncio
    async def test_no_uid_raises_403(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        from agentportcore.engine.server.deps.object_auth import require_minio_access

        with pytest.raises(HTTPException) as exc:
            await require_minio_access("mm/uploads", "", capability="read")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_default_user_raises_403(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        from agentportcore.engine.server.deps.object_auth import require_minio_access

        with pytest.raises(HTTPException) as exc:
            await require_minio_access("mm/uploads", "default-user", capability="read")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_no_tenant_resolution_raises_403(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _resolve_identity(monkeypatch, tenant_id="")
        from agentportcore.engine.server.deps.object_auth import require_minio_access

        with pytest.raises(HTTPException) as exc:
            await require_minio_access("mm/uploads", "u1", capability="read")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_no_permission_raises_403(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _resolve_identity(monkeypatch)
        _mock_adapter(monkeypatch, authorize_results=[False])
        from agentportcore.engine.server.deps.object_auth import require_minio_access

        with pytest.raises(HTTPException) as exc:
            await require_minio_access("mm/uploads", "u1", capability="read")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_granted_allowed(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _resolve_identity(monkeypatch)
        _mock_adapter(monkeypatch, authorize_results=[True])
        from agentportcore.engine.server.deps.object_auth import require_minio_access

        await require_minio_access("mm/uploads", "u1", capability="read")

    @pytest.mark.asyncio
    async def test_trusted_internal_service_bypasses(self, monkeypatch):
        _setup_trusted(monkeypatch)
        from agentportcore.engine.server.deps.object_auth import require_minio_access

        await require_minio_access("mm/uploads", "svc-1", capability="read")


class TestRequireMinioKeyAccessPrefixContainment:
    @pytest.mark.asyncio
    async def test_ancestor_prefix_grant_allows_descendant_object(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _resolve_identity(monkeypatch)
        _mock_adapter(monkeypatch, authorize_results=[False, True])
        from agentportcore.engine.server.deps.object_auth import require_minio_key_access

        await require_minio_key_access("mm", "uploads/general/20261128/a.png", "u1", capability="read")

    @pytest.mark.asyncio
    async def test_no_prefix_grant_raises_403(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _resolve_identity(monkeypatch)
        _mock_adapter(monkeypatch, authorize_results=[False, False, False])
        from agentportcore.engine.server.deps.object_auth import require_minio_key_access

        with pytest.raises(HTTPException) as exc:
            await require_minio_key_access("mm", "uploads/general/a.png", "u1", capability="write")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_top_level_key_checks_bucket_level_grant(self, monkeypatch):
        _setup_untrusted(monkeypatch)
        _resolve_identity(monkeypatch)
        adapter = _mock_adapter(monkeypatch, authorize_results=[True])
        from agentportcore.engine.server.deps.object_auth import require_minio_key_access

        await require_minio_key_access("mm", "a.png", "u1", capability="read")
        args, _ = adapter.authorize.call_args
        assert args[1] == "mm/"


class TestFilterMinioPrefixes:
    @pytest.mark.asyncio
    async def test_no_uid_returns_empty(self, monkeypatch):
        from agentportcore.engine.server.deps.object_auth import filter_minio_prefixes

        assert await filter_minio_prefixes("mm", ["uploads", "shared"], "") == set()
        assert await filter_minio_prefixes("mm", ["uploads"], "default-user") == set()

    @pytest.mark.asyncio
    async def test_returns_only_readable_prefixes(self, monkeypatch):
        _resolve_identity(monkeypatch)
        adapter = _mock_adapter(monkeypatch, filter_results=["mm/uploads", "mm/shared"])
        from agentportcore.engine.server.deps.object_auth import filter_minio_prefixes

        result = await filter_minio_prefixes("mm", ["uploads", "secret", "shared"], "u1")
        assert result == {"mm/uploads", "mm/shared"}
        args, kwargs = adapter.filter_readable.call_args
        assert args[0] == "minio"
        assert set(args[1]) == {"mm/uploads", "mm/secret", "mm/shared"}
        assert args[2] == "u1"
        assert kwargs["action"] == "read"


class TestGrantMinioOwner:
    @pytest.mark.asyncio
    async def test_skips_when_no_uid(self, monkeypatch):
        _resolve_identity(monkeypatch)
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.server.deps.object_auth import grant_minio_owner

        await grant_minio_owner("mm", "uploads/general", "")
        await grant_minio_owner("mm", "uploads/general", "default-user")
        adapter.grant.assert_not_called()

    @pytest.mark.asyncio
    async def test_grants_owner_to_uploader(self, monkeypatch):
        _resolve_identity(monkeypatch, tenant_id="t1")
        adapter = _mock_adapter(monkeypatch)
        from agentportcore.engine.server.deps.object_auth import grant_minio_owner

        await grant_minio_owner("mm", "uploads/general", "u1")
        adapter.grant.assert_awaited_once()
        kwargs = adapter.grant.call_args.kwargs
        assert kwargs["resource_type"] == "minio"
        assert kwargs["resource_id"] == "mm/uploads/general"
        assert kwargs["subject_type"] == "user"
        assert kwargs["subject_id"] == "u1"
        assert kwargs["role"] == "owner"
        assert kwargs["tenant_id"] == "t1"

    @pytest.mark.asyncio
    async def test_grant_failure_does_not_raise(self, monkeypatch):
        _resolve_identity(monkeypatch)
        adapter = _mock_adapter(monkeypatch)
        adapter.grant = AsyncMock(side_effect=RuntimeError("db down"))
        from agentportcore.engine.server.deps.object_auth import grant_minio_owner

        await grant_minio_owner("mm", "uploads", "u1")