from __future__ import annotations

import types

import pytest
from cryptography.fernet import Fernet

import agentportcore.engine.infrastructure.secret_manager as sm


def _settings(**kw):
    base = dict(app_env="dev", secret_master_key=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


@pytest.fixture(autouse=True)
def _reset():
    sm.reset_secret_manager()
    yield
    sm.reset_secret_manager()


def test_encrypt_decrypt_roundtrip(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key=key))
    mgr = sm.get_secret_manager()
    assert mgr.ephemeral is False
    ct = mgr.encrypt("hello-secret")
    assert ct != "hello-secret"
    assert mgr.decrypt(ct) == "hello-secret"


def test_empty_returns_empty(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key=key))
    mgr = sm.get_secret_manager()
    assert mgr.encrypt("") == ""
    assert mgr.decrypt("") == ""


def test_dev_ephemeral_fallback_when_no_key(monkeypatch):
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key=None, app_env="dev"))
    mgr = sm.get_secret_manager()
    assert mgr.ephemeral is True
    assert mgr.decrypt(mgr.encrypt("x")) == "x"


def test_prod_missing_key_raises(monkeypatch):
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key=None, app_env="prod"))
    with pytest.raises(sm.SecretError):
        sm.get_secret_manager()


def test_invalid_master_key_raises(monkeypatch):
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key="not-a-valid-fernet-key", app_env="dev"))
    with pytest.raises(sm.SecretError):
        sm.get_secret_manager()


def test_decrypt_with_wrong_key_fails(monkeypatch):
    key1 = Fernet.generate_key().decode()
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key=key1, app_env="dev"))
    mgr1 = sm.get_secret_manager()
    ct = mgr1.encrypt("secret")

    sm.reset_secret_manager()
    key2 = Fernet.generate_key().decode()
    monkeypatch.setattr(sm, "get_settings", lambda: _settings(secret_master_key=key2, app_env="dev"))
    mgr2 = sm.get_secret_manager()
    with pytest.raises(sm.SecretError):
        mgr2.decrypt(ct)


def test_is_fernet_token_detects():
    key = Fernet.generate_key().decode()
    mgr = sm.SecretManager(key, "dev")
    ct = mgr.encrypt("data")
    assert sm.is_fernet_token(ct) is True
    assert sm.is_fernet_token("plain-text") is False
    assert sm.is_fernet_token("") is False