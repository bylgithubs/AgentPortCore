from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.entities.tenant import Tenant
from agentportcore.engine.infrastructure.postgres.tenant_repository import (
    hash_api_key,
    tenant_repository,
)
from agentportcore.engine.server.routers import protocol

pytestmark = pytest.mark.asyncio


def _fake_request(headers: dict[str, str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(headers=headers or {})


class _FakeTenantRepo:
    def __init__(self, tenant_by_hash: dict[str, Tenant]):
        self._tenant_by_hash = tenant_by_hash
        self.calls: list[str] = []

    async def get_by_api_key(self, api_key_hash: str) -> Tenant | None:
        self.calls.append(api_key_hash)
        return self._tenant_by_hash.get(api_key_hash)


@pytest.fixture
def patch_settings(monkeypatch):
    s = get_settings()
    state = (s.mcp_server_auth_required, s.mcp_api_key_default_role)

    def _apply(*, auth_required: bool = True, default_role: str = "member"):
        monkeypatch.setattr(s, "mcp_server_auth_required", auth_required)
        monkeypatch.setattr(s, "mcp_api_key_default_role", default_role)

    yield _apply

    monkeypatch.setattr(s, "mcp_server_auth_required", state[0])
    monkeypatch.setattr(s, "mcp_api_key_default_role", state[1])


async def test_jwt_user_takes_precedence_over_api_key(patch_settings):
    patch_settings(auth_required=True, default_role="member")
    jwt_user = SimpleNamespace(uid="u-internal", role="super_admin")
    req = _fake_request({"X-API-Key": "some-key"})

    principal = await protocol.get_mcp_principal(req, user=jwt_user)

    assert principal is jwt_user


async def test_no_credentials_returns_none(patch_settings):
    patch_settings(auth_required=True)
    principal = await protocol.get_mcp_principal(_fake_request(), user=None)
    assert principal is None


async def test_valid_api_key_resolves_mcp_client_principal(patch_settings, monkeypatch):
    patch_settings(auth_required=True, default_role="member")
    tenant = Tenant(tenant_id="t1", name="Tenant One")
    key = "ak_live_123456"
    fake = _FakeTenantRepo({hash_api_key(key): tenant})
    monkeypatch.setattr(tenant_repository, "get_by_api_key", fake.get_by_api_key)

    principal = await protocol.get_mcp_principal(
        _fake_request({"X-API-Key": key}), user=None
    )

    assert isinstance(principal, protocol.McpClientPrincipal)
    assert principal.uid == "mcp_client:t1"
    assert principal.tenant_id == "t1"
    assert principal.role == "member"
    assert fake.calls == [hash_api_key(key)]


async def test_invalid_api_key_returns_none(patch_settings, monkeypatch):
    patch_settings(auth_required=True)
    fake = _FakeTenantRepo({})
    monkeypatch.setattr(tenant_repository, "get_by_api_key", fake.get_by_api_key)

    principal = await protocol.get_mcp_principal(
        _fake_request({"X-API-Key": "ak_bad"}), user=None
    )

    assert principal is None
    assert fake.calls == [hash_api_key("ak_bad")]


async def test_api_key_default_role_drives_scope(patch_settings, monkeypatch):
    patch_settings(auth_required=True, default_role="viewer")
    tenant = Tenant(tenant_id="t2", name="Tenant Two")
    key = "ak_viewer"
    monkeypatch.setattr(
        tenant_repository,
        "get_by_api_key",
        _FakeTenantRepo({hash_api_key(key): tenant}).get_by_api_key,
    )

    principal = await protocol.get_mcp_principal(
        _fake_request({"X-API-Key": key}), user=None
    )

    assert isinstance(principal, protocol.McpClientPrincipal)
    assert principal.role == "viewer"


async def test_repo_exception_fails_closed(patch_settings, monkeypatch):
    patch_settings(auth_required=True)

    async def _boom(_hash: str):
        raise RuntimeError("db down")

    monkeypatch.setattr(tenant_repository, "get_by_api_key", _boom)

    principal = await protocol.get_mcp_principal(
        _fake_request({"X-API-Key": "ak_x"}), user=None
    )
    assert principal is None


async def test_mcp_current_user_fail_close_when_required(patch_settings):
    patch_settings(auth_required=True)
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        await protocol._mcp_current_user(principal=None)
    assert exc.value.status_code == 401


async def test_mcp_current_user_allows_when_not_required(patch_settings):
    patch_settings(auth_required=False)
    assert await protocol._mcp_current_user(principal=None) is None


async def test_mcp_current_user_returns_principal_when_present(patch_settings):
    patch_settings(auth_required=True)
    p = protocol.McpClientPrincipal(uid="mcp_client:t9", role="member", tenant_id="t9")
    assert await protocol._mcp_current_user(principal=p) is p