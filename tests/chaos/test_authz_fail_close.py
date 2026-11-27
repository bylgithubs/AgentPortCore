"""7.19.7 Chaos 故障注入基线 — 权限链路 fail-close 语义回归.

覆盖故障场景:
  1. authz-service 宕机
  2. SpiceDB / OPA 不可用
  3. 网络分区 / 超时
  4. 缓存雪崩
  5. ContextVar (current_tenant) 丢失
  6. prod 配置被错误切换到非安全值

断言: 异常场景一律 fail-close (拒绝), 降级符合预期, 绝不误放行.
不引入新依赖, 仅用 monkeypatch / 轻量 fake 对象注入故障.
作为 prod 发布门禁之一 (CI chaos job).
"""
from __future__ import annotations

import asyncio
import contextvars
import types

import pytest

pytestmark = pytest.mark.chaos


class _FakeResp:
    def __init__(self, status_code: int = 200, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload=None, *, fail: bool = False, exc=None, status: int = 200) -> None:
        self._payload = payload
        self._fail = fail
        self._exc = exc
        self._status = status
        self.post_calls: list = []

    async def post(self, path, json=None, headers=None):
        self.post_calls.append((path, json))
        if self._fail:
            from agentportcore.engine.infrastructure.authz.errors import AuthzUpstreamError

            raise AuthzUpstreamError("boom")
        if self._exc is not None:
            raise self._exc
        return _FakeResp(status_code=self._status, payload=self._payload)

    async def get(self, path, params=None, headers=None):
        if self._fail or self._exc is not None:
            from agentportcore.engine.infrastructure.authz.errors import AuthzUpstreamError

            raise AuthzUpstreamError("boom")
        return _FakeResp(payload=self._payload)

    async def aclose(self) -> None:
        pass


class _BoomCache:
    def get(self, key):
        raise RuntimeError("cache backend crashed (avalanche)")

    def set(self, key, value) -> None:
        raise RuntimeError("cache backend crashed (avalanche)")

    def clear(self) -> None:
        pass


# ── 入口层: security_gate.permission_check_node 端到端 fail-close ──


def _patch_gate(monkeypatch, exc) -> None:
    async def _boom(*a, **k):
        raise exc

    monkeypatch.setattr(
        "agentportcore.engine.infrastructure.postgres.security_gateway_adapter.verify_four_layer_gate",
        _boom,
    )


async def test_chaos_authz_service_down_blocks_at_gate(monkeypatch):
    from agentportcore.engine.orchestrator import security_gate

    _patch_gate(monkeypatch, ConnectionError("authz-service connection refused"))
    out = await security_gate.permission_check_node({"uid": "u1", "project_id": 1})
    assert out["blocked"] is True
    assert out["permission_passed"] is False
    assert "fail_close" in out["block_reason"]


async def test_chaos_network_partition_timeout_blocks_at_gate(monkeypatch):
    from agentportcore.engine.orchestrator import security_gate

    _patch_gate(monkeypatch, asyncio.TimeoutError("network partition / read timeout"))
    out = await security_gate.permission_check_node({"uid": "u1"})
    assert out["blocked"] is True
    assert out["permission_passed"] is False


async def test_chaos_unexpected_error_blocks_at_gate(monkeypatch):
    from agentportcore.engine.orchestrator import security_gate

    _patch_gate(monkeypatch, RuntimeError("unexpected boom"))
    out = await security_gate.permission_check_node({"uid": "u1"})
    assert out["blocked"] is True
    assert out["permission_passed"] is False


async def test_chaos_empty_uid_blocked():
    from agentportcore.engine.orchestrator import security_gate

    out = await security_gate.permission_check_node({"uid": ""})
    assert out["blocked"] is True
    assert out["permission_passed"] is False


# ── 适配器层: AuthzServiceAdapter 上游故障 fail-close ──


def _adapter(**kw):
    from agentportcore.engine.infrastructure.authz.authz_service_adapter import AuthzServiceAdapter

    return AuthzServiceAdapter("http://authz:8080", token="t", timeout=1.0, **kw)


async def test_chaos_spicedb_opa_unavailable_returns_false():
    ad = _adapter(client=_FakeClient(fail=True))
    assert await ad.authorize("project", "1", "u1", action="read", tenant_id="t1") is False
    await ad.aclose()


async def test_chaos_http_network_error_returns_false():
    import httpx

    ad = _adapter(client=_FakeClient(exc=httpx.ConnectError("connection refused")))
    assert await ad.authorize("project", "1", "u1") is False
    await ad.aclose()


async def test_chaos_filter_readable_upstream_error_returns_empty():
    ad = _adapter(client=_FakeClient(fail=True))
    assert await ad.filter_readable("project", ["1", "2"], "u1") == []
    await ad.aclose()


# ── 缓存雪崩: 降级 + 不误放行 ──


async def test_chaos_cache_avalanche_degrades_to_upstream_when_upstream_ok():
    ad = _adapter(client=_FakeClient(payload={"allow": True}), cache=_BoomCache())
    # cache get/set 抛异常 → 降级走上游 → 上游返回 allow (不误拒绝)
    assert await ad.authorize("project", "1", "u1") is True
    await ad.aclose()


async def test_chaos_cache_avalanche_then_upstream_down_is_fail_close():
    ad = _adapter(client=_FakeClient(fail=True), cache=_BoomCache())
    # cache 崩 + 上游崩 → fail-close 拒绝, 绝不放行
    assert await ad.authorize("project", "1", "u1") is False
    await ad.aclose()


# ── ContextVar 丢失: 不默认放行 ──


def test_chaos_current_tenant_missing_raises_lookup_error():
    from agentportcore.engine.server.middleware import current_tenant

    blank = contextvars.Context()

    def _probe():
        with pytest.raises(LookupError):
            current_tenant.get()

    blank.run(_probe)


class _FakeRequest:
    def __init__(self, headers=None) -> None:
        self.headers = headers or {}


def test_chaos_rate_limit_falls_back_to_ip_when_tenant_missing():
    from agentportcore.engine.server.middleware import RateLimitMiddleware

    blank = contextvars.Context()

    def _probe():
        # current_tenant 未设置 → _resolve_limit_key 捕获 LookupError → tenant_id 空
        # 无 Authorization → uid 空 → 回退 client_ip 兜底 (绝不放行)
        key = RateLimitMiddleware._resolve_limit_key(_FakeRequest(), "10.0.0.9")
        assert key.startswith("ip:")
        assert "10.0.0.9" in key

    blank.run(_probe)


# ── prod 配置被错误切换到非安全值: 启动拦截 ──


def _prod_settings(**kw):
    base = dict(
        app_env="prod",
        jwt_secret="a-very-long-random-production-secret-not-the-default",
        secret_master_key="x" * 32,
        secret_manager_impl="local",
        dev_skip_mfa=False,
        dev_fixed_token=False,
        mcp_server_auth_required=True,
    )
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_chaos_prod_config_flipped_to_unsafe_is_blocked():
    from agentportcore.engine.server.main import _assert_production_security

    with pytest.raises(SystemExit):
        _assert_production_security(_prod_settings(mcp_server_auth_required=False))