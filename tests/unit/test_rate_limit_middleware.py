from __future__ import annotations

import asyncio
from contextvars import ContextVar

from agentportcore.engine.server.middleware import (
    RateLimitMiddleware,
    current_tenant,
)


class _FakeReq:
    def __init__(self, headers: dict | None = None):
        self.headers = headers or {}


def _run(coro):
    return asyncio.run(coro)


def test_resolve_limit_key_uses_tenant_and_uid():
    """7.13: 有 current_tenant + Bearer token 时, key = t:{tid}:u:{uid}."""
    from agentportcore.engine.domain.entities.tenant import Tenant
    from agentportcore.engine.domain.stable.services.auth_service import get_auth_service

    token = get_auth_service().create_access_token(uid="u1", tenant_id="t1", role="member")
    req = _FakeReq({"Authorization": f"Bearer {token}"})

    ctx = current_tenant.set(Tenant(tenant_id="t1", name="T1"))
    try:
        key = RateLimitMiddleware._resolve_limit_key(req, "1.2.3.4")
    finally:
        current_tenant.reset(ctx)
    assert key == "t:t1:u:u1"


def test_resolve_limit_key_falls_back_to_ip(monkeypatch):
    """无 current_tenant 且无 Bearer token 时, 回退 client_ip 兜底."""
    monkeypatch.setattr(
        "agentportcore.engine.server.middleware.current_tenant", ContextVar("empty_tenant")
    )
    req = _FakeReq({})
    key = RateLimitMiddleware._resolve_limit_key(req, "9.9.9.9")
    assert key == "ip:9.9.9.9"


def test_check_allowed_isolated_by_key():
    """速率桶按 key 隔离: 同 key 超限拒绝, 不同 key 不受影响."""
    mw = RateLimitMiddleware(app=None, default_rpm=2, redis_url="")
    assert _run(mw._check_allowed("k1")) is True
    assert _run(mw._check_allowed("k1")) is True
    assert _run(mw._check_allowed("k1")) is False
    assert _run(mw._check_allowed("k2")) is True