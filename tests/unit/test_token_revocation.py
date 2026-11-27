from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.asyncio


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, tuple[bytes, int]] = {}

    async def setex(self, key: str, ttl: int, value: str) -> None:
        self.store[key] = (str(value).encode(), int(ttl))

    async def get(self, key: str) -> bytes | None:
        entry = self.store.get(key)
        return entry[0] if entry is not None else None

    async def exists(self, key: str) -> int:
        return 1 if key in self.store else 0


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()

    async def _get():
        return fake

    import agentportcore.engine.infrastructure.cache.redis_cache as rc

    monkeypatch.setattr(rc, "get_redis", _get)
    return fake


async def test_access_and_refresh_tokens_carry_jti():
    from agentportcore.engine.domain.stable.services.auth_service import get_auth_service

    svc = get_auth_service()
    access = svc.create_access_token(uid="u1", tenant_id="t1", role="member")
    refresh = svc.create_refresh_token(uid="u1", tenant_id="t1")
    ap = svc.decode_token(access)
    rp = svc.decode_token(refresh)
    assert ap is not None and ap.get("jti")
    assert rp is not None and rp.get("jti")
    assert ap["jti"] != rp["jti"]


async def test_revoke_user_tokens_invalidates_old_token(fake_redis):
    from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
    from agentportcore.engine.infrastructure.authz.token_revocation import (
        is_token_revoked,
        revoke_user_tokens,
    )

    svc = get_auth_service()
    old_token = svc.create_access_token(uid="u2", tenant_id="t1", role="member")
    old_payload = svc.decode_token(old_token)

    assert await is_token_revoked(old_payload) is False

    await revoke_user_tokens("u2")

    assert await is_token_revoked(old_payload) is True

    new_token = svc.create_access_token(uid="u2", tenant_id="t1", role="member")
    new_payload = svc.decode_token(new_token)
    assert await is_token_revoked(new_payload) is False


async def test_blacklist_jti_revokes_specific_token(fake_redis):
    from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
    from agentportcore.engine.infrastructure.authz.token_revocation import (
        blacklist_jti,
        is_token_revoked,
    )

    svc = get_auth_service()
    tok = svc.create_access_token(uid="u3", tenant_id="t1", role="member")
    payload = svc.decode_token(tok)
    jti = payload["jti"]

    assert await is_token_revoked(payload) is False
    await blacklist_jti(jti, ttl_seconds=60)
    assert await is_token_revoked(payload) is True


async def test_redis_unavailable_gracefully_allows(monkeypatch):
    async def _none():
        return None

    import agentportcore.engine.infrastructure.cache.redis_cache as rc

    monkeypatch.setattr(rc, "get_redis", _none)

    from agentportcore.engine.infrastructure.authz.token_revocation import is_token_revoked

    payload = {"sub": "u4", "jti": "j1", "iat": time.time() - 100}
    assert await is_token_revoked(payload) is False


async def test_disabled_setting_skips_revocation(fake_redis, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_token_revocation_enabled", False)

    from agentportcore.engine.infrastructure.authz.token_revocation import (
        is_token_revoked,
        revoke_user_tokens,
    )

    await revoke_user_tokens("u5")
    payload = {"sub": "u5", "jti": "j2", "iat": time.time() - 100}
    assert await is_token_revoked(payload) is False


async def test_revoked_before_boundary_iat_equal_not_revoked(fake_redis):
    from agentportcore.engine.infrastructure.authz.token_revocation import (
        is_token_revoked,
        revoke_user_tokens,
    )

    iat = int(time.time())
    await revoke_user_tokens("u6")
    payload = {"sub": "u6", "jti": "j3", "iat": iat + 10}
    assert await is_token_revoked(payload) is False


async def test_payload_without_jti_still_uses_uid_revocation(fake_redis):
    from agentportcore.engine.infrastructure.authz.token_revocation import (
        is_token_revoked,
        revoke_user_tokens,
    )

    await revoke_user_tokens("u7")
    payload = {"sub": "u7", "iat": time.time() - 100}
    assert await is_token_revoked(payload) is True