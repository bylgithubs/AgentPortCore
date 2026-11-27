from __future__ import annotations

import os

import pyotp
import pytest

os.environ.setdefault("AGENTPORTCORE_APP_ENV", "test")


@pytest.fixture(autouse=True)
def _reset_singletons():
    from agentportcore.engine.domain.stable.services import mfa_service as mfa_mod
    from agentportcore.engine.domain.stable.services import auth_service as auth_mod
    from agentportcore.engine.infrastructure import secret_manager as sm_mod

    mfa_mod._mfa_service = None
    auth_mod._auth_service = None
    sm_mod._manager = None
    yield
    mfa_mod._mfa_service = None
    auth_mod._auth_service = None
    sm_mod._manager = None


def test_generate_secret_and_provisioning_uri():
    from agentportcore.engine.domain.stable.services.mfa_service import get_mfa_service

    mfa = get_mfa_service()
    secret = mfa.generate_secret()
    assert isinstance(secret, str) and len(secret) >= 16
    uri = mfa.build_provisioning_uri(account_name="alice", secret=secret)
    assert uri.startswith("otpauth://totp/")
    assert "AgentPortCore" in uri


def test_verify_totp_correct_and_incorrect():
    from agentportcore.engine.domain.stable.services.mfa_service import get_mfa_service

    mfa = get_mfa_service()
    secret = mfa.generate_secret()
    code = pyotp.TOTP(secret).now()
    assert mfa.verify_totp(secret, code) is True
    assert mfa.verify_totp(secret, "000000") is False
    assert mfa.verify_totp("", code) is False
    assert mfa.verify_totp(secret, "") is False


def test_secret_encrypt_decrypt_roundtrip():
    from agentportcore.engine.domain.stable.services.mfa_service import get_mfa_service

    mfa = get_mfa_service()
    secret = mfa.generate_secret()
    enc = mfa.encrypt_secret(secret)
    assert enc and enc != secret
    assert mfa.decrypt_secret(enc) == secret
    assert mfa.decrypt_secret(None) == ""
    assert mfa.decrypt_secret("") == ""


def test_challenge_token_verify_and_reject():
    from agentportcore.engine.domain.stable.services.mfa_service import get_mfa_service
    from agentportcore.engine.domain.stable.services.auth_service import get_auth_service

    mfa = get_mfa_service()
    tok = mfa.create_challenge_token(uid="usr_1", tenant_id="t1")
    payload = mfa.verify_challenge_token(tok)
    assert payload is not None
    assert payload["sub"] == "usr_1"
    assert payload["tenant_id"] == "t1"
    assert payload["type"] == "mfa_challenge"

    assert mfa.verify_challenge_token("garbage") is None
    access = get_auth_service().create_access_token(uid="usr_1", tenant_id="t1", role="member")
    assert mfa.verify_challenge_token(access) is None
    refresh = get_auth_service().create_refresh_token(uid="usr_1", tenant_id="t1")
    assert mfa.verify_challenge_token(refresh) is None


def test_dev_skip_mfa_bypasses_verification(monkeypatch):
    monkeypatch.setenv("AGENTPORTCORE_APP_ENV", "test")
    monkeypatch.setenv("AGENTPORTCORE_DEV_SKIP_MFA", "true")
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.domain.stable.services import mfa_service as mfa_mod

    get_settings.cache_clear() if hasattr(get_settings, "cache_clear") else None
    mfa_mod._mfa_service = None
    s = get_settings()
    assert s.dev_skip_mfa is True
    mfa = mfa_mod.get_mfa_service()
    assert mfa.verify_totp("", "000000") is True