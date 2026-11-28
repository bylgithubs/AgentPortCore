from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.sso_service import SsoError, SsoService


def _cfg(**overrides):
    base = dict(
        client_id="cid",
        client_secret=__import__("pydantic").SecretStr("csec"),
        discovery_url=None,
        authorize_url="https://idp/authorize",
        access_token_url="https://idp/token",
        userinfo_url="https://idp/userinfo",
        scopes=["openid", "email", "profile"],
        tenant_id="global",
        default_role="member",
        get_plain_client_secret=lambda: "csec",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.fixture
def svc():
    return SsoService()


def test_state_token_roundtrip(svc):
    token = svc.create_state_token("okta")
    assert svc.verify_state_token(token, "okta") is True
    assert svc.verify_state_token(token, "google") is False
    assert svc.verify_state_token("", "okta") is False
    assert svc.verify_state_token("garbage", "okta") is False


def test_state_token_expired(svc, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(time, "time", lambda: 1_000_000_000)
    token = svc.create_state_token("okta")
    monkeypatch.setattr(time, "time", lambda: 1_000_000_000 + 700)
    assert svc.verify_state_token(token, "okta") is False


@pytest.mark.asyncio
async def test_build_authorize_url_includes_state_and_redirect(svc, monkeypatch):
    svc._discovery_cache.clear()
    monkeypatch.setattr(svc, "_endpoints", AsyncMock(return_value=("https://idp/authorize", None, None)))
    monkeypatch.setattr(svc, "get_provider", lambda name: _cfg())

    captured = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

        def create_authorization_url(self, url, redirect_uri=None, state=None):
            captured["redirect_uri"] = redirect_uri
            captured["state"] = state
            return f"{url}?state={state}", state

    import agentportcore.engine.domain.stable.services.sso_service as sso_mod

    monkeypatch.setattr(sso_mod, "AsyncOAuth2Client", FakeClient)
    url = await svc.build_authorize_url("okta", "https://api/cb")
    assert "state=" in url
    assert captured["redirect_uri"] == "https://api/cb"
    assert captured["kwargs"]["scope"] == "openid email profile"


@pytest.mark.asyncio
async def test_exchange_from_id_token(svc, monkeypatch):
    settings = get_settings()
    id_token = jwt.encode(
        {"sub": "sub-1", "email": "a@b.com", "name": "Alice"},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    monkeypatch.setattr(svc, "_endpoints", AsyncMock(return_value=(None, "https://idp/token", None)))
    monkeypatch.setattr(svc, "get_provider", lambda name: _cfg(userinfo_url=None))

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def fetch_token(self, token_url, code=None, redirect_uri=None):
            return {"access_token": "atk", "id_token": id_token}

    import agentportcore.engine.domain.stable.services.sso_service as sso_mod

    monkeypatch.setattr(sso_mod, "AsyncOAuth2Client", FakeClient)
    identity = await svc.exchange("okta", "https://api/cb", "code")
    assert identity["sub"] == "sub-1"
    assert identity["email"] == "a@b.com"
    assert identity["name"] == "Alice"


@pytest.mark.asyncio
async def test_exchange_from_id_token_includes_groups_claim(svc, monkeypatch):
    settings = get_settings()
    id_token = jwt.encode(
        {"sub": "sub-1", "email": "a@b.com", "name": "Alice", "groups": ["g-eng", "g-eng", "g-ops"]},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    monkeypatch.setattr(svc, "_endpoints", AsyncMock(return_value=(None, "https://idp/token", None)))
    monkeypatch.setattr(svc, "get_provider", lambda name: _cfg(userinfo_url=None))

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def fetch_token(self, token_url, code=None, redirect_uri=None):
            return {"access_token": "atk", "id_token": id_token}

    import agentportcore.engine.domain.stable.services.sso_service as sso_mod

    monkeypatch.setattr(sso_mod, "AsyncOAuth2Client", FakeClient)
    identity = await svc.exchange("okta", "https://api/cb", "code")
    assert identity["groups"] == ["g-eng", "g-ops"]


def test_normalize_groups_handles_strings_and_dicts(svc):
    raw = ["g1", {"id": "g2"}, {"value": "g3"}, {"externalId": "g4"}, {"displayName": "g5"}, "", None]
    assert SsoService._normalize_groups(raw) == ["g1", "g2", "g3", "g4", "g5"]
    assert SsoService._normalize_groups(None) == []
    assert SsoService._normalize_groups("g1") == []
    # 去重保序
    assert SsoService._normalize_groups(["a", "b", "a"]) == ["a", "b"]


@pytest.mark.asyncio
async def test_exchange_missing_sub_raises(svc, monkeypatch):
    monkeypatch.setattr(svc, "_endpoints", AsyncMock(return_value=(None, "https://idp/token", None)))
    monkeypatch.setattr(svc, "get_provider", lambda name: _cfg(userinfo_url=None))

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def fetch_token(self, token_url, code=None, redirect_uri=None):
            return {"access_token": "atk"}

    import agentportcore.engine.domain.stable.services.sso_service as sso_mod

    monkeypatch.setattr(sso_mod, "AsyncOAuth2Client", FakeClient)
    with pytest.raises(SsoError):
        await svc.exchange("okta", "https://api/cb", "code")


def test_unknown_provider_raises(svc):
    assert svc.get_provider("nope") is None