from __future__ import annotations

import time

import jwt
import pytest

from agentportcore.engine.domain.stable.services.auth_service import AuthService


@pytest.fixture
def svc(monkeypatch):
    return AuthService()


class TestServiceToken:
    """7.7.7 service account token: scope + short TTL + tenant binding + kid rotation reuse."""

    def test_create_and_verify_ok(self, svc):
        tok = svc.create_service_token(uid="svc-1", scopes=["kb:read"], tenant_id="t1")
        payload = svc.verify_service_token(tok, required_scope="kb:read", tenant_id="t1")
        assert payload is not None
        assert payload["type"] == "service"
        assert payload["sub"] == "svc-1"
        assert payload["tenant_id"] == "t1"
        assert payload["scope"] == ["kb:read"]
        assert payload["jti"]

    def test_scope_mismatch_returns_none(self, svc):
        tok = svc.create_service_token(uid="svc-1", scopes=["kb:read"], tenant_id="t1")
        assert svc.verify_service_token(tok, required_scope="kb:write") is None

    def test_tenant_mismatch_returns_none(self, svc):
        tok = svc.create_service_token(uid="svc-1", scopes=["kb:read"], tenant_id="t1")
        assert svc.verify_service_token(tok, tenant_id="t2") is None

    def test_no_required_constraints_accepts(self, svc):
        tok = svc.create_service_token(uid="svc-1", scopes=["kb:read"], tenant_id="t1")
        assert svc.verify_service_token(tok) is not None

    def test_access_token_not_accepted_as_service(self, svc):
        tok = svc.create_access_token(uid="u1", tenant_id="t1", role="member")
        assert svc.verify_service_token(tok) is None

    def test_refresh_token_not_accepted_as_service(self, svc):
        tok = svc.create_refresh_token(uid="u1", tenant_id="t1")
        assert svc.verify_service_token(tok) is None

    def test_ttl_clamped_to_max(self, svc):
        tok = svc.create_service_token(uid="svc-1", scopes=["x"], tenant_id="t1", ttl_seconds=999999)
        payload = jwt.decode(tok, options={"verify_signature": False})
        assert payload["exp"] - payload["iat"] <= 3600

    def test_default_ttl_used_when_omitted(self, svc):
        tok = svc.create_service_token(uid="svc-1", scopes=["x"], tenant_id="t1")
        payload = jwt.decode(tok, options={"verify_signature": False})
        assert 800 <= payload["exp"] - payload["iat"] <= 1000

    def test_expired_token_returns_none(self, svc, monkeypatch):
        tok = svc.create_service_token(uid="svc-1", scopes=["x"], tenant_id="t1", ttl_seconds=1)
        time.sleep(1.2)
        assert svc.verify_service_token(tok) is None

    def test_kid_header_when_rotation_configured(self, monkeypatch):
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        monkeypatch.setattr(settings, "jwt_active_kid", "k1")
        monkeypatch.setattr(settings, "jwt_keys", {"k1": "rotated-secret-123456"})
        rotated = AuthService()
        tok = rotated.create_service_token(uid="svc-1", scopes=["x"], tenant_id="t1")
        header = jwt.get_unverified_header(tok)
        assert header.get("kid") == "k1"
        assert rotated.verify_service_token(tok, required_scope="x", tenant_id="t1") is not None