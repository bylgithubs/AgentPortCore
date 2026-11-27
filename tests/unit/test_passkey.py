from __future__ import annotations

import json
import time

import pytest

from agentportcore.engine.domain.stable.services.passkey_service import PasskeyError, PasskeyService


@pytest.fixture
def svc():
    return PasskeyService()


def test_resolve_rp_id_strips_port(svc):
    assert svc.resolve_rp_id("localhost:8000") == "localhost"
    assert svc.resolve_rp_id("api.example.com") == "api.example.com"
    assert svc.resolve_rp_id(None) == "localhost"


def test_resolve_rp_id_uses_config_override(svc, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod

    monkeypatch.setattr(settings_mod.get_settings(), "passkey_rp_id", "example.com")
    assert svc.resolve_rp_id("localhost:8000") == "example.com"


def test_check_origin_trusts_when_allowlist_empty(svc):
    assert svc.check_origin("https://app.example.com") == "https://app.example.com"


def test_check_origin_rejects_outside_allowlist(svc, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod

    monkeypatch.setattr(
        settings_mod.get_settings(), "passkey_allowed_origins", ["https://app.example.com"]
    )
    with pytest.raises(PasskeyError):
        svc.check_origin("https://evil.com")
    assert svc.check_origin("https://app.example.com") == "https://app.example.com"


def test_check_origin_missing_raises(svc):
    with pytest.raises(PasskeyError):
        svc.check_origin(None)


def test_challenge_token_roundtrip_and_reject(svc):
    token = svc._sign_challenge("reg", "u1", b"challenge-bytes")
    challenge = svc._verify_challenge(token, "reg", "u1")
    assert challenge == b"challenge-bytes"
    with pytest.raises(PasskeyError):
        svc._verify_challenge(token, "auth", "u1")
    with pytest.raises(PasskeyError):
        svc._verify_challenge(token, "reg", "u2")
    with pytest.raises(PasskeyError):
        svc._verify_challenge("garbage", "reg", "u1")
    with pytest.raises(PasskeyError):
        svc._verify_challenge("", "reg", "u1")


def test_challenge_token_expired(svc, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1_000_000_000)
    token = svc._sign_challenge("reg", "u1", b"x")
    monkeypatch.setattr(time, "time", lambda: 1_000_000_000 + 400)
    with pytest.raises(PasskeyError):
        svc._verify_challenge(token, "reg", "u1")


def test_begin_registration_returns_options_with_challenge(svc):
    result = svc.begin_registration("u1", "alice", "localhost")
    assert "options" in result and "challenge_token" in result
    opts = json.loads(result["options"])
    assert opts["rp"]["id"] == "localhost"
    assert opts["user"]["name"] == "alice"
    assert opts.get("challenge")


def test_begin_authentication_no_credentials_allow_none(svc):
    result = svc.begin_authentication("u1", [], "localhost")
    opts = json.loads(result["options"])
    assert opts.get("challenge")
    # allowCredentials 应为空/缺省, 触发 discoverable credential 登录
    assert not opts.get("allowCredentials")


def test_finish_registration_with_invalid_credential_raises(svc):
    token = svc._sign_challenge("reg", "u1", b"challenge")
    with pytest.raises(PasskeyError):
        svc.finish_registration("u1", {"id": "x", "rawId": "x", "response": {}}, token, "localhost", "https://app")


def test_finish_authentication_unknown_credential_raises(svc):
    token = svc._sign_challenge("auth", "u1", b"challenge")
    with pytest.raises(PasskeyError):
        svc.finish_authentication(
            "u1",
            [{"credential_id": "other", "public_key": "", "sign_count": 0}],
            {"id": "mine", "rawId": "mine", "response": {}},
            token,
            "localhost",
            "https://app",
        )