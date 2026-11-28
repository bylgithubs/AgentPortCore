from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from agentportcore.engine.infrastructure.authz import (
    AuthzServiceAdapter,
    AuthzUpstreamError,
    TTLCache,
)
from agentportcore.engine.infrastructure.authz import user_sync as us
from agentportcore.engine.infrastructure.authz.memory_adapter import InMemoryPermissionAdapter
from agentportcore.engine.infrastructure.authz.spicedb_client import PERMISSION_HAS, PERMISSION_NO

from authz_service.service import AuthzService
from authz_service.user_resolver import UserIdentity


# ── TTLCache ──────────────────────────────────────────────────
def test_cache_set_get_and_expire():
    cache = TTLCache(max_size=10, ttl_seconds=60)
    assert cache.get("a") is None
    cache.set("a", 1)
    assert cache.get("a") == 1


def test_cache_ttl_expiry():
    cache = TTLCache(max_size=10, ttl_seconds=0)
    cache.set("a", 1)
    assert cache.get("a") is None


def test_cache_clear():
    cache = TTLCache(max_size=10, ttl_seconds=60)
    cache.set("a", 1)
    cache.clear()
    assert cache.get("a") is None


def test_cache_lru_eviction():
    cache = TTLCache(max_size=2, ttl_seconds=60)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.set("c", 3)  # evicts "a"
    assert cache.get("a") is None
    assert cache.get("b") == 2
    assert cache.get("c") == 3


# ── InMemoryPermissionAdapter (契约 + 行为) ───────────────────
@pytest.mark.asyncio
async def test_memory_adapter_grant_authorize_revoke():
    ad = InMemoryPermissionAdapter()
    await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")
    assert await ad.authorize("kb", "kb1", "u1", action="delete") is True
    assert await ad.authorize("kb", "kb1", "u1", action="read") is True
    await ad.revoke("kb", "kb1", "user", "u1")
    assert await ad.authorize("kb", "kb1", "u1", action="read") is False


@pytest.mark.asyncio
async def test_memory_adapter_role_matrix():
    ad = InMemoryPermissionAdapter()
    await ad.grant("kb", "kb1", "user", "u2", "viewer", tenant_id="t1")
    assert await ad.authorize("kb", "kb1", "u2", action="read") is True
    assert await ad.authorize("kb", "kb1", "u2", action="write") is False


@pytest.mark.asyncio
async def test_memory_adapter_tenant_and_group_subject():
    ad = InMemoryPermissionAdapter()
    await ad.grant("kb", "kb1", "tenant", "t1", "member", tenant_id="t1")
    await ad.grant("kb", "kb2", "group", "d1", "viewer", tenant_id="t1")
    assert await ad.authorize("kb", "kb1", "u9", action="read", tenant_id="t1") is True
    assert await ad.authorize("kb", "kb1", "u9", action="read", tenant_id="t2") is False
    assert await ad.authorize("kb", "kb2", "u9", action="read", group_ids=["d1"]) is True


@pytest.mark.asyncio
async def test_memory_adapter_filter_and_list():
    ad = InMemoryPermissionAdapter()
    await ad.grant("kb", "kb1", "user", "u1", "member", tenant_id="t1")
    await ad.grant("kb", "kb2", "user", "u1", "viewer", tenant_id="t1")
    res = await ad.filter_readable("kb", ["kb1", "kb2", "kb3"], "u1")
    assert set(res) == {"kb1", "kb2"}
    perms = await ad.list_permissions("kb", "kb1")
    assert any(p["role"] == "member" and p["subject_id"] == "u1" for p in perms)


@pytest.mark.asyncio
async def test_memory_adapter_system_action():
    ad = InMemoryPermissionAdapter()
    ad.set_user_role("admin", "super_admin")
    ad.set_user_role("viewer", "viewer")
    assert await ad.check_system_action("admin", "system:manage") is True
    assert await ad.check_system_action("viewer", "system:manage") is False


# ── AuthzServiceAdapter (fail-close / cache / shadow) ─────────
class _FakeResp:
    def __init__(self, status_code: int = 200, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload=None, *, fail: bool = False, status: int = 200) -> None:
        self._payload = payload
        self._fail = fail
        self._status = status
        self.post_calls: list = []
        self.get_calls: list = []

    async def post(self, path, json=None, headers=None):
        self.post_calls.append((path, json))
        if self._fail:
            raise AuthzUpstreamError("boom")
        return _FakeResp(status_code=self._status, payload=self._payload)

    async def get(self, path, params=None, headers=None):
        self.get_calls.append((path, params))
        if self._fail:
            raise AuthzUpstreamError("boom")
        return _FakeResp(status_code=self._status, payload=self._payload)


@pytest.mark.asyncio
async def test_adapter_authorize_success_and_cache():
    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client)
    assert await ad.authorize("kb", "kb1", "u1") is True
    assert await ad.authorize("kb", "kb1", "u1") is True  # cached
    assert len(client.post_calls) == 1  # only one upstream call


@pytest.mark.asyncio
async def test_adapter_fail_close_on_upstream_error():
    client = _FakeClient(fail=True)
    ad = AuthzServiceAdapter("http://x", client=client)
    assert await ad.authorize("kb", "kb1", "u1") is False
    assert await ad.filter_readable("kb", ["kb1"], "u1") == []
    assert await ad.list_permissions("kb", "kb1") == []


@pytest.mark.asyncio
async def test_adapter_grant_clears_cache():
    client = _FakeClient(payload={"allow": False})
    ad = AuthzServiceAdapter("http://x", client=client)
    await ad.authorize("kb", "kb1", "u1")
    assert len(client.post_calls) == 1
    client._payload = {"allow": True}
    await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")
    assert await ad.authorize("kb", "kb1", "u1") is True
    assert len(client.post_calls) == 3  # chk + write + chk again


@pytest.mark.asyncio
async def test_adapter_shadow_does_not_affect_result():
    class _Shadow:
        def __init__(self):
            self.calls = 0

        async def authorize(self, *a, **k):
            self.calls += 1
            return False  # mismatches authz True

        async def filter_readable(self, *a, **k):
            return []

        async def grant(self, *a, **k):
            pass

        async def revoke(self, *a, **k):
            pass

    shadow = _Shadow()
    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client, shadow_adapter=shadow)
    # 影子结果 False 不应覆盖主路径 True
    assert await ad.authorize("kb", "kb1", "u1") is True
    assert shadow.calls == 1


# ── AuthzService 管线 (RBAC → ReBAC → ABAC) ───────────────────
class _ShadowWrite:
    def __init__(self) -> None:
        self.granted: list = []
        self.revoked: list = []

    async def grant(self, rt, rid, st, sid, role, *, tenant_id):
        self.granted.append((rt, rid, st, sid, role, tenant_id))

    async def revoke(self, rt, rid, st, sid):
        self.revoked.append((rt, rid, st, sid))

    async def authorize(self, *a, **k):
        return False

    async def filter_readable(self, *a, **k):
        return []


@pytest.mark.asyncio
async def test_adapter_dual_write_grant_pg_then_authz():
    shadow = _ShadowWrite()
    client = _FakeClient(payload={})
    ad = AuthzServiceAdapter("http://x", client=client, shadow_adapter=shadow)
    await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")
    # 先落 PG (源), 再写 authz-service
    assert shadow.granted == [("kb", "kb1", "user", "u1", "owner", "t1")]
    assert len(client.post_calls) == 1


@pytest.mark.asyncio
async def test_adapter_dual_write_authz_failure_swallowed_when_shadow():
    shadow = _ShadowWrite()
    client = _FakeClient(fail=True)
    ad = AuthzServiceAdapter("http://x", client=client, shadow_adapter=shadow)
    # 影子期 authz-service 写失败不应抛错, PG 仍为源
    await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")
    assert shadow.granted == [("kb", "kb1", "user", "u1", "owner", "t1")]


@pytest.mark.asyncio
async def test_adapter_grant_failure_raises_without_shadow():
    client = _FakeClient(fail=True)
    ad = AuthzServiceAdapter("http://x", client=client)
    with pytest.raises(AuthzUpstreamError):
        await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")


# ── AuthzService 管线 (RBAC → ReBAC → ABAC) ───────────────────
class _FakeSpiceDB:
    def __init__(self, has: bool = True) -> None:
        self._has = has
        self.checks = 0

    async def check(self, *a, **k):
        self.checks += 1
        return PERMISSION_HAS if self._has else PERMISSION_NO

    async def write_relationships(self, **k):
        return None

    async def read_relationships(self, *a, **k):
        return []


class _FakeOPA:
    def __init__(self, allow: bool = True, *, fail: bool = False) -> None:
        self._allow = allow
        self._fail = fail
        self.evals = 0

    async def evaluate(self, data):
        self.evals += 1
        if self._fail:
            raise AuthzUpstreamError("opa down")
        return {"allow": self._allow, "reason": "test"}


async def _resolver(uid: str) -> UserIdentity | None:
    if uid == "missing":
        return None
    inactive = uid == "inactive"
    return UserIdentity(uid=uid, role=uid, tenant_id="t1", is_active=not inactive)


@pytest.mark.asyncio
async def test_service_system_action_rbac():
    svc = AuthzService(_FakeSpiceDB(), _FakeOPA(), _resolver)
    assert (await svc.system_check("super_admin", "system:manage"))["allow"] is True
    assert (await svc.system_check("viewer", "system:manage"))["allow"] is False
    assert (await svc.system_check("missing", "system:manage"))["allow"] is False


@pytest.mark.asyncio
async def test_service_tenant_resource_parity():
    svc = AuthzService(_FakeSpiceDB(), _FakeOPA(), _resolver)
    # support 跨租户放行 (system_action_allowed)
    assert (await svc.check("tenant", "t9", "support", "system:view"))["allow"] is True
    # member 非同租户拒绝
    assert (await svc.check("tenant", "t9", "member", "read"))["allow"] is False


@pytest.mark.asyncio
async def test_service_rebac_allow_deny():
    svc_allow = AuthzService(_FakeSpiceDB(has=True), _FakeOPA(), _resolver)
    assert (await svc_allow.check("kb", "kb1", "member", "read"))["allow"] is True
    svc_deny = AuthzService(_FakeSpiceDB(has=False), _FakeOPA(), _resolver)
    assert (await svc_deny.check("kb", "kb1", "member", "read"))["allow"] is False


@pytest.mark.asyncio
async def test_service_unknown_user_or_resource_fail_close():
    svc = AuthzService(_FakeSpiceDB(), _FakeOPA(), _resolver)
    assert (await svc.check("kb", "kb1", "missing", "read"))["allow"] is False
    assert (await svc.check("kb", "kb1", "inactive", "read"))["allow"] is False
    assert (await svc.check("unknown_type", "x", "member", "read"))["allow"] is False


@pytest.mark.asyncio
async def test_service_spicedb_unavailable_fail_close():
    class _BoomSpice:
        async def check(self, *a, **k):
            raise AuthzUpstreamError("down")

    svc = AuthzService(_BoomSpice(), _FakeOPA(), _resolver)
    assert (await svc.check("kb", "kb1", "member", "read"))["allow"] is False


@pytest.mark.asyncio
async def test_service_abac_modes():
    svc = AuthzService(_FakeSpiceDB(has=True), _FakeOPA(allow=False), _resolver, default_abac_mode="off")
    # off: 不评估 OPA
    r = await svc.check("kb", "kb1", "member", "read")
    assert r["allow"] is True
    assert svc._opa.evals == 0

    r = await svc.check("kb", "kb1", "member", "read", abac_mode="log_only")
    assert r["allow"] is True  # log_only 不拦截

    r = await svc.check("kb", "kb1", "member", "read", abac_mode="enforce")
    assert r["allow"] is False  # enforce 拦截


@pytest.mark.asyncio
async def test_service_abac_unavailable_enforce_denies():
    svc = AuthzService(_FakeSpiceDB(has=True), _FakeOPA(fail=True), _resolver)
    assert (await svc.check("kb", "kb1", "member", "read", abac_mode="enforce"))["allow"] is False
    assert (await svc.check("kb", "kb1", "member", "read", abac_mode="log_only"))["allow"] is True


@pytest.mark.asyncio
async def test_service_bulk_check():
    svc = AuthzService(_FakeSpiceDB(has=True), _FakeOPA(), _resolver)
    r = await svc.bulk_check("kb", ["kb1", "kb2", "kb3"], "member", "read")
    assert set(r["allowed"]) == {"kb1", "kb2", "kb3"}


# ── 7.14.1 组递归授权 (祖先链 inherited_member) ──────────────
class _GroupAwareSpice:
    """按 subject_type 区分 user/group 的假 SpiceDB."""

    def __init__(self, user_allow: bool = False, group_allow: bool = True) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self._user_allow = user_allow
        self._group_allow = group_allow

    async def check(self, resource_type, resource_id, action, subject_type, subject_id, **kw):
        self.calls.append((subject_type, subject_id, kw.get("subject_relation", "")))
        if subject_type == "group":
            return PERMISSION_HAS if self._group_allow else PERMISSION_NO
        return PERMISSION_HAS if self._user_allow else PERMISSION_NO


@pytest.mark.asyncio
async def test_service_group_ancestor_allows_when_user_denied(monkeypatch):
    spice = _GroupAwareSpice(user_allow=False, group_allow=True)
    svc = AuthzService(spice, _FakeOPA(), _resolver)

    async def _ancestors(group_ids: list[str], tenant_id: str) -> list[str]:
        return ["d2", "d1"]

    monkeypatch.setattr(AuthzService, "_group_ancestor_ids", staticmethod(_ancestors))

    r = await svc.check("kb", "kb1", "member", "read", group_ids=["d1"])
    assert r["allow"] is True
    assert ("user", "member", "") in spice.calls
    # 组校验必须以 inherited_member 为 optionalRelation
    assert any(c[0] == "group" and c[2] == "inherited_member" for c in spice.calls)


@pytest.mark.asyncio
async def test_service_group_ancestor_empty_denies(monkeypatch):
    spice = _GroupAwareSpice(user_allow=False, group_allow=True)
    svc = AuthzService(spice, _FakeOPA(), _resolver)

    async def _ancestors(group_ids: list[str], tenant_id: str) -> list[str]:
        return []

    monkeypatch.setattr(AuthzService, "_group_ancestor_ids", staticmethod(_ancestors))

    r = await svc.check("kb", "kb1", "member", "read", group_ids=["d1"])
    assert r["allow"] is False
    assert not any(c[0] == "group" for c in spice.calls)


@pytest.mark.asyncio
async def test_service_no_group_check_when_user_allowed(monkeypatch):
    spice = _GroupAwareSpice(user_allow=True, group_allow=True)
    svc = AuthzService(spice, _FakeOPA(), _resolver)

    called = {"hit": False}

    async def _ancestors(group_ids: list[str], tenant_id: str) -> list[str]:
        called["hit"] = True
        return ["d1"]

    monkeypatch.setattr(AuthzService, "_group_ancestor_ids", staticmethod(_ancestors))

    r = await svc.check("kb", "kb1", "member", "read", group_ids=["d1"])
    assert r["allow"] is True
    assert called["hit"] is False  # user 已放行, 短路不查组
    assert spice.calls == [("user", "member", "")]


@pytest.mark.asyncio
async def test_service_no_group_without_group_ids(monkeypatch):
    spice = _GroupAwareSpice(user_allow=False, group_allow=True)
    svc = AuthzService(spice, _FakeOPA(), _resolver)

    called = {"hit": False}

    async def _ancestors(group_ids: list[str], tenant_id: str) -> list[str]:
        called["hit"] = True
        return ["d1"]

    monkeypatch.setattr(AuthzService, "_group_ancestor_ids", staticmethod(_ancestors))

    r = await svc.check("kb", "kb1", "member", "read")
    assert r["allow"] is False
    assert called["hit"] is False  # 未传 group_ids 不触发祖先解析


# ── 用户身份增量同步 (7.3.10) ─────────────────────────────────
class _FakeSpice:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.closed = False
        self.rels_by_type: dict[str, list[dict]] = {}

    async def write_relationships(self, writes=None, deletes=None):
        self.calls.append((writes or [], deletes or []))

    async def read_relationships(self, resource_type, resource_id=None, subject_type=None, subject_id=None, **kwargs):
        return list(self.rels_by_type.get(resource_type, []))

    async def aclose(self):
        self.closed = True


def _us_settings(impl: str = "postgres", shadow: bool = False):
    return SimpleNamespace(
        permission_adapter_impl=impl,
        authz_service_shadow_enabled=shadow,
        spicedb_http_url="http://spicedb",
        spicedb_token="",
        authz_service_timeout_seconds=1.0,
    )


@pytest.mark.asyncio
async def test_user_sync_disabled_in_default_mode(monkeypatch):
    fake = _FakeSpice()
    monkeypatch.setattr(us, "get_settings", lambda: _us_settings())
    monkeypatch.setattr(us, "SpiceDBClient", lambda *a, **k: fake)
    monkeypatch.setattr(us, "_invalidate_sdk_cache", lambda: None)
    await us.sync_user_tenant_membership("u1", "t1", "owner")
    await us.purge_user_relationships("u1")
    assert fake.calls == []
    assert fake.closed is False


@pytest.mark.asyncio
async def test_user_sync_writes_correct_relation_and_invalidates(monkeypatch):
    fake = _FakeSpice()
    monkeypatch.setattr(us, "get_settings", lambda: _us_settings(impl="authz_service"))
    monkeypatch.setattr(us, "SpiceDBClient", lambda *a, **k: fake)
    invalidated = []
    monkeypatch.setattr(us, "_invalidate_sdk_cache", lambda: invalidated.append(1))
    await us.sync_user_tenant_membership("u1", "t1", "owner")
    assert fake.closed is True
    writes, deletes = fake.calls[0]
    assert len(writes) == 1
    rel = writes[0]["relationship"]
    assert rel["resource"] == {"objectType": "tenant", "objectId": "t1"}
    assert rel["relation"] == "owner"
    assert rel["subject"]["object"] == {"objectType": "user", "objectId": "u1"}
    assert {d["relationship"]["relation"] for d in deletes} == {"member", "viewer"}
    assert invalidated == [1]


@pytest.mark.asyncio
async def test_user_sync_role_change_idempotent_in_shadow(monkeypatch):
    fake = _FakeSpice()
    monkeypatch.setattr(us, "get_settings", lambda: _us_settings(shadow=True))
    monkeypatch.setattr(us, "SpiceDBClient", lambda *a, **k: fake)
    monkeypatch.setattr(us, "_invalidate_sdk_cache", lambda: None)
    await us.sync_user_tenant_membership("u2", "t1", "member")
    writes, deletes = fake.calls[0]
    assert writes[0]["relationship"]["relation"] == "member"
    assert {d["relationship"]["relation"] for d in deletes} == {"owner", "viewer"}


@pytest.mark.asyncio
async def test_user_sync_purge_deletes_all_relationships(monkeypatch):
    """7.3.10: 禁用/删除清理该用户在全部资源类型上的关系 (含各资源 owner/member)."""
    fake = _FakeSpice()
    fake.rels_by_type = {
        "tenant": [{"resource": {"objectType": "tenant", "objectId": "t1"}, "relation": "member",
                    "subject": {"object": {"objectType": "user", "objectId": "u9"}}}],
        "kb": [{"resource": {"objectType": "kb", "objectId": "k1"}, "relation": "owner",
                "subject": {"object": {"objectType": "user", "objectId": "u9"}}}],
    }
    monkeypatch.setattr(us, "get_settings", lambda: _us_settings(impl="authz_service"))
    monkeypatch.setattr(us, "SpiceDBClient", lambda *a, **k: fake)
    monkeypatch.setattr(us, "_invalidate_sdk_cache", lambda: None)
    await us.purge_user_relationships("u9")
    writes, deletes = fake.calls[0]
    assert writes == []
    assert len(deletes) == 2
    assert {d["relationship"]["relation"] for d in deletes} == {"member", "owner"}
    assert {d["relationship"]["resource"]["objectType"] for d in deletes} == {"tenant", "kb"}


@pytest.mark.asyncio
async def test_user_sync_failure_is_swallowed(monkeypatch):
    class _Boom:
        async def read_relationships(self, *a, **kw):
            return []

        async def write_relationships(self, **kw):
            raise RuntimeError("spicedb down")

        async def aclose(self):
            pass

    monkeypatch.setattr(us, "get_settings", lambda: _us_settings(impl="authz_service"))
    monkeypatch.setattr(us, "SpiceDBClient", lambda *a, **k: _Boom())
    monkeypatch.setattr(us, "_invalidate_sdk_cache", lambda: None)
    await us.sync_user_tenant_membership("u1", "t1", "owner")
    await us.purge_user_relationships("u1")


# ── 权限审计接入 (7.9: authorize 拒绝/grant/revoke 分层归因) ────
def test_audit_reason_to_layer_mapping():
    from agentportcore.engine.infrastructure.authz.audit import reason_to_layer

    assert reason_to_layer("unknown_user") == "rbac"
    assert reason_to_layer("unknown_resource_type") == "rbac"
    assert reason_to_layer("rebac_denied") == "rebac"
    assert reason_to_layer("agent_delegation_denied") == "rebac"
    assert reason_to_layer("abac_denied") == "abac"
    assert reason_to_layer("abac_risk_tighten") == "abac"
    assert reason_to_layer("opa_unavailable") == "abac"
    assert reason_to_layer("spicedb_unavailable") == "infra"
    # OPA 自定义 reason 统一以 abac_ 前缀, 前缀兜底到 abac (避免漏配映射被错误归为 rebac)
    assert reason_to_layer("abac_high_risk_sandbox") == "abac"
    assert reason_to_layer("abac_custom_policy_xyz") == "abac"
    assert reason_to_layer(None) == "rebac"
    assert reason_to_layer("") == "rebac"
    assert reason_to_layer("anything_else") == "rebac"


def test_audit_record_functions_swallow_audit_failure(monkeypatch):
    from agentportcore.engine.infrastructure.authz import audit as am

    class _BoomLogger:
        def log(self, **kw):
            raise RuntimeError("audit store down")

    monkeypatch.setattr(am, "_audit", lambda: _BoomLogger())
    am.record_authz_deny(resource_type="kb", resource_id="x", uid="u", action="read", layer="rebac")
    am.record_authz_grant(resource_type="kb", resource_id="x", subject_type="user", subject_id="u", role="owner", tenant_id="t")
    am.record_authz_revoke(resource_type="kb", resource_id="x", subject_type="user", subject_id="u")
    am.record_login(identifier="i", tenant_id="t", success=True)
    am.record_login(identifier="i", tenant_id="t", success=False, reason="bad")


@pytest.mark.asyncio
async def test_adapter_records_deny_with_layer_attribution(monkeypatch):
    import agentportcore.engine.infrastructure.authz.authz_service_adapter as ad_mod

    recorded = []
    monkeypatch.setattr(ad_mod, "record_authz_deny", lambda **kw: recorded.append(kw))
    client = _FakeClient(payload={"allow": False, "reason": "rebac_denied"})
    ad = AuthzServiceAdapter("http://x", client=client, cache_enabled=False)
    assert await ad.authorize("kb", "kb1", "u1", action="read", tenant_id="t1") is False
    assert len(recorded) == 1
    assert recorded[0]["layer"] == "rebac"
    assert recorded[0]["reason"] == "rebac_denied"
    assert recorded[0]["resource_type"] == "kb"
    assert recorded[0]["uid"] == "u1"


@pytest.mark.asyncio
async def test_adapter_failclose_records_infra_layer(monkeypatch):
    import agentportcore.engine.infrastructure.authz.authz_service_adapter as ad_mod

    recorded = []
    monkeypatch.setattr(ad_mod, "record_authz_deny", lambda **kw: recorded.append(kw))
    client = _FakeClient(fail=True)
    ad = AuthzServiceAdapter("http://x", client=client, cache_enabled=False)
    assert await ad.authorize("kb", "kb1", "u1") is False
    assert recorded[0]["layer"] == "infra"
    assert recorded[0]["reason"] == "authz_service_unavailable"


@pytest.mark.asyncio
async def test_adapter_records_grant_and_revoke(monkeypatch):
    import agentportcore.engine.infrastructure.authz.authz_service_adapter as ad_mod

    granted, revoked = [], []
    monkeypatch.setattr(ad_mod, "record_authz_grant", lambda **kw: granted.append(kw))
    monkeypatch.setattr(ad_mod, "record_authz_revoke", lambda **kw: revoked.append(kw))
    client = _FakeClient(payload={})
    ad = AuthzServiceAdapter("http://x", client=client)
    await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")
    await ad.revoke("kb", "kb1", "user", "u1")
    assert granted and granted[0]["role"] == "owner" and granted[0]["tenant_id"] == "t1"
    assert revoked and revoked[0]["subject_id"] == "u1"


@pytest.mark.asyncio
async def test_pg_adapter_records_deny_with_layer(monkeypatch):
    import agentportcore.engine.infrastructure.postgres.permission_adapter as pg_mod

    recorded = []
    monkeypatch.setattr(pg_mod, "record_authz_deny", lambda **kw: recorded.append(kw))
    ad = pg_mod.PostgresPermissionAdapter()

    async def _deny(*a, **k):
        return False

    monkeypatch.setattr(ad, "_authorize_impl", _deny)
    assert await ad.authorize("kb", "kb1", "u1", action="read", tenant_id="t1") is False
    assert await ad.authorize("system", "", "u1", action="system:manage") is False
    assert await ad.authorize("tenant", "t1", "u1", action="user:manage") is False
    layers = {r["resource_type"]: r["layer"] for r in recorded}
    assert layers["kb"] == "rebac"
    assert layers["system"] == "rbac"
    assert layers["tenant"] == "rbac"


# ── 7.17.3 高安全动作绕过本地缓存直查 ─────────────────────────
@pytest.mark.asyncio
async def test_adapter_bypass_actions_skip_cache_on_delete():
    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client, bypass_actions=["delete"])
    assert await ad.authorize("kb", "kb1", "u1", action="delete") is True
    assert await ad.authorize("kb", "kb1", "u1", action="delete") is True
    assert len(client.post_calls) == 2  # delete 不命中缓存, 每次直查上游


@pytest.mark.asyncio
async def test_adapter_bypass_actions_still_caches_normal_read():
    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client, bypass_actions=["delete"])
    assert await ad.authorize("kb", "kb1", "u1", action="read") is True
    assert await ad.authorize("kb", "kb1", "u1", action="read") is True
    assert len(client.post_calls) == 1  # read 走缓存, 第二次不打上游


# ── 7.18 Agent 身份与委托授权上下文透传 ───────────────────────
@pytest.mark.asyncio
async def test_adapter_delegation_propagates_acting_agent_id():
    from agentportcore.engine.infrastructure.authz.delegation import (
        clear_delegation,
        delegation_context,
    )

    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client, cache_enabled=False)
    try:
        with delegation_context("user-1", "agent-inst-9"):
            assert await ad.authorize("kb", "kb1", "user-1", action="invoke") is True
            await ad.filter_readable("kb", ["kb1"], "user-1")
    finally:
        clear_delegation()
    assert client.post_calls[0][0] == "/v1/authz/check"
    assert client.post_calls[0][1]["acting_agent_id"] == "agent-inst-9"
    assert client.post_calls[0][1]["uid"] == "user-1"
    assert client.post_calls[1][0] == "/v1/authz/bulk_check"
    assert client.post_calls[1][1]["acting_agent_id"] == "agent-inst-9"


@pytest.mark.asyncio
async def test_adapter_delegation_absent_sends_empty_acting_agent():
    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client, cache_enabled=False)
    assert await ad.authorize("kb", "kb1", "u1") is True
    assert client.post_calls[0][1]["acting_agent_id"] == ""


@pytest.mark.asyncio
async def test_adapter_delegation_incomplete_context_does_not_set():
    """委托上下文缺一时走普通 user 校验 (fail-close 语义, 不设置 acting_agent)."""
    from agentportcore.engine.infrastructure.authz.delegation import (
        clear_delegation,
        delegation_context,
        get_delegation,
    )

    try:
        with delegation_context("", "agent-1"):
            assert get_delegation() == (None, None)
        with delegation_context("u1", ""):
            assert get_delegation() == (None, None)
    finally:
        clear_delegation()


@pytest.mark.asyncio
async def test_adapter_cache_key_isolates_by_acting_agent():
    """不同 acting_agent 的同一资源判定缓存条目隔离, 结果不得串扰 (7.18)."""
    from agentportcore.engine.infrastructure.authz.delegation import (
        clear_delegation,
        delegation_context,
    )

    client = _FakeClient(payload={"allow": True})
    ad = AuthzServiceAdapter("http://x", client=client)
    try:
        with delegation_context("u1", "agent-A"):
            await ad.authorize("kb", "kb1", "u1")
        with delegation_context("u1", "agent-B"):
            await ad.authorize("kb", "kb1", "u1")
    finally:
        clear_delegation()
    assert len(client.post_calls) == 2  # 两个 agent 各自缓存 miss, 独立条目


# ── 7.17.4 grant/revoke 广播跨实例缓存失效 ───────────────────
@pytest.mark.asyncio
async def test_adapter_grant_and_revoke_publish_invalidation(monkeypatch):
    import agentportcore.engine.infrastructure.authz.authz_service_adapter as ad_mod

    published = []

    async def _fake_publish():
        published.append(1)

    monkeypatch.setattr(ad_mod, "publish_authz_cache_invalidation", _fake_publish)
    client = _FakeClient(payload={})
    ad = AuthzServiceAdapter("http://x", client=client)
    await ad.grant("kb", "kb1", "user", "u1", "owner", tenant_id="t1")
    await ad.revoke("kb", "kb1", "user", "u1")
    assert published == [1, 1]


@pytest.mark.asyncio
async def test_user_sync_invalidates_and_publishes(monkeypatch):
    """用户身份同步后清本地缓存并广播跨实例失效 (7.17.4)."""
    published = []

    async def _fake_publish():
        published.append(1)

    import agentportcore.engine.infrastructure.authz.cache_invalidation as ci

    monkeypatch.setattr(ci, "publish_authz_cache_invalidation", _fake_publish)
    fake = _FakeSpice()
    monkeypatch.setattr(us, "get_settings", lambda: _us_settings(impl="authz_service"))
    monkeypatch.setattr(us, "SpiceDBClient", lambda *a, **k: fake)
    await us.sync_user_tenant_membership("u1", "t1", "owner")
    await us.purge_user_relationships("u1")
    assert published == [1, 1]

# ── P2 验证观测: ABAC 动态属性全链路透传 (mfa_verified / classification) ──
class _CapturingOPA:
    def __init__(self, allow: bool = True) -> None:
        self._allow = allow
        self.inputs: list = []

    async def evaluate(self, data):
        self.inputs.append(data)
        return {"allow": self._allow, "reason": "ok"}


def _patch_risk_profile(monkeypatch, classification: str = "confidential"):
    import agentportcore.engine.infrastructure.authz.risk_profile as rp

    async def _fake_cls(resource_type, resource_id):
        return classification

    async def _fake_risk(*a, **k):
        return "low"

    async def _fake_gate(*a, **k):
        return True

    monkeypatch.setattr(rp, "get_resource_classification", _fake_cls)
    monkeypatch.setattr(rp, "get_risk_level", _fake_risk)
    monkeypatch.setattr(rp, "abac_risk_gate", _fake_gate)


@pytest.mark.asyncio
async def test_service_abac_input_carries_mfa_verified_and_real_classification(monkeypatch):
    _patch_risk_profile(monkeypatch, classification="confidential")
    opa = _CapturingOPA(allow=True)
    svc = AuthzService(_FakeSpiceDB(has=True), opa, _resolver)

    r = await svc.check("kb", "kb1", "member", "write", abac_mode="enforce", mfa_verified=True)
    assert r["allow"] is True
    last = opa.inputs[-1]
    assert last["subject"]["mfa_verified"] is True
    assert last["resource"]["classification"] == "confidential"  # 真实取值, 非硬编码 standard

    await svc.check("kb", "kb1", "member", "write", abac_mode="enforce", mfa_verified=False)
    assert opa.inputs[-1]["subject"]["mfa_verified"] is False


@pytest.mark.asyncio
async def test_service_delegation_carries_mfa_verified_to_abac(monkeypatch):
    _patch_risk_profile(monkeypatch, classification="internal")
    opa = _CapturingOPA(allow=True)
    svc = AuthzService(_FakeSpiceDB(has=True), opa, _resolver)
    r = await svc.check(
        "kb", "kb1", "member", "read",
        abac_mode="enforce", acting_agent_id="agent1", mfa_verified=True,
    )
    assert r["allow"] is True
    assert opa.inputs, "委托路径应评估 OPA"
    assert opa.inputs[-1]["subject"]["mfa_verified"] is True


@pytest.mark.asyncio
async def test_adapter_authorize_propagates_mfa_verified_and_isolates_cache():
    from agentportcore.engine.infrastructure.authz.delegation import current_mfa_verified

    class _PathAwareClient(_FakeClient):
        async def post(self, path, json=None, headers=None):
            self.post_calls.append((path, json))
            if path.endswith("/bulk_check"):
                return _FakeResp(payload={"allowed": ["kb1"]})
            return _FakeResp(payload={"allow": True})

    client = _PathAwareClient()
    ad = AuthzServiceAdapter("http://x", client=client)

    token = current_mfa_verified.set(True)
    try:
        assert await ad.authorize("kb", "kb1", "u1") is True
        assert client.post_calls[-1][1]["mfa_verified"] is True
    finally:
        current_mfa_verified.reset(token)

    # 切换 MFA 状态后缓存键应隔离, 再次打上游
    token2 = current_mfa_verified.set(False)
    try:
        assert await ad.authorize("kb", "kb1", "u1") is True
        assert client.post_calls[-1][1]["mfa_verified"] is False
        # filter_readable 同样透传
        assert await ad.filter_readable("kb", ["kb1"], "u1") == ["kb1"]
        assert client.post_calls[-1][1]["mfa_verified"] is False
    finally:
        current_mfa_verified.reset(token2)

    # authorize 两次 (True/False) + filter_readable 一次 = 3 次上游调用, 无缓存串扰
    assert len(client.post_calls) == 3
