from __future__ import annotations

import types

import jwt
import pytest

import agentportcore.engine.domain.stable.services.auth_service as auth_mod

DEFAULT_SECRET = "default-secret-for-testing-1234567890"
KEY_OLD = "old-rotation-secret-aaaaaaaaaaaaaaaa"
KEY_NEW = "new-rotation-secret-bbbbbbbbbbbbbbbb"


def _settings(**kw):
    base = dict(
        argon2_time_cost=1,
        argon2_memory_cost=1024,
        argon2_parallelism=1,
        jwt_secret=DEFAULT_SECRET,
        jwt_algorithm="HS256",
        jwt_keys={},
        jwt_active_kid=None,
        jwt_access_expire_minutes=60,
        jwt_refresh_expire_days=7,
        service_token_max_ttl_seconds=3600,
        service_token_default_ttl_seconds=900,
    )
    base.update(kw)
    return types.SimpleNamespace(**base)


def _make(monkeypatch, **kw):
    monkeypatch.setattr(auth_mod, "get_settings", lambda: _settings(**kw))
    return auth_mod.AuthService()


def test_default_no_kid_backward_compat(monkeypatch):
    svc = _make(monkeypatch)
    tok = svc.create_access_token(uid="u1", tenant_id="t1", role="member")
    header = jwt.get_unverified_header(tok)
    assert "kid" not in header
    payload = svc.decode_token(tok)
    assert payload is not None and payload["sub"] == "u1"


def test_sign_with_active_kid_carries_header(monkeypatch):
    svc = _make(monkeypatch, jwt_keys={"k1": KEY_OLD}, jwt_active_kid="k1")
    tok = svc.create_access_token(uid="u2", tenant_id="t1", role="member")
    assert jwt.get_unverified_header(tok)["kid"] == "k1"
    assert svc.decode_token(tok) is not None


def test_rotate_active_kid_old_token_still_valid(monkeypatch):
    old_svc = _make(monkeypatch, jwt_keys={"k1": KEY_OLD}, jwt_active_kid="k1")
    old_token = old_svc.create_access_token(uid="u3", tenant_id="t1", role="member")

    new_svc = _make(
        monkeypatch,
        jwt_keys={"k1": KEY_OLD, "k2": KEY_NEW},
        jwt_active_kid="k2",
    )
    new_token = new_svc.create_access_token(uid="u3", tenant_id="t1", role="member")
    assert jwt.get_unverified_header(new_token)["kid"] == "k2"
    assert new_svc.decode_token(new_token) is not None
    assert new_svc.decode_token(old_token) is not None


def test_token_signed_by_removed_key_fails_after_rotation(monkeypatch):
    old_svc = _make(monkeypatch, jwt_keys={"k1": KEY_OLD}, jwt_active_kid="k1")
    old_token = old_svc.create_access_token(uid="u4", tenant_id="t1", role="member")

    new_svc = _make(monkeypatch, jwt_keys={"k2": KEY_NEW}, jwt_active_kid="k2")
    assert new_svc.decode_token(old_token) is None


def test_active_kid_not_in_keys_falls_back_to_default(monkeypatch):
    svc = _make(monkeypatch, jwt_keys={"k2": KEY_NEW}, jwt_active_kid="k1")
    tok = svc.create_access_token(uid="u5", tenant_id="t1", role="member")
    header = jwt.get_unverified_header(tok)
    assert "kid" not in header
    assert svc.decode_token(tok) is not None


def test_token_with_unknown_kid_falls_back_to_default_secret(monkeypatch):
    legacy_svc = _make(monkeypatch, jwt_keys={}, jwt_active_kid=None)
    legacy_token = legacy_svc.create_access_token(uid="u6", tenant_id="t1", role="member")
    rotated_svc = _make(monkeypatch, jwt_keys={"k2": KEY_NEW}, jwt_active_kid="k2")
    assert rotated_svc.decode_token(legacy_token) is not None