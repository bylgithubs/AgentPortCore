"""7.6 基础设施隔离单元测试: Redis / MinIO 租户前缀, SSE 降级, PG RLS 上下文注入.

覆盖 fail-close / 向后兼容语义:
- 无租户上下文时不注入前缀 / 不注入 RLS (兼容后台任务 / CLI / 全局缓存)
- 有上下文时加幂等前缀
- 非 PG 环境不执行 RLS SQL
- 开关可一键关闭
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.server.middleware import current_tenant, current_user


@pytest.fixture
def ctx():
    """ContextVar 管理: 测试内设置租户/用户, teardown 自动 reset, 避免污染其他用例."""
    tokens: list = []

    def set_ctx(tid: str | None = None, uid: str | None = None) -> None:
        if tid is not None:
            tokens.append((current_tenant, current_tenant.set(SimpleNamespace(tenant_id=tid))))
        if uid is not None:
            tokens.append((current_user, current_user.set(SimpleNamespace(uid=uid))))

    yield set_ctx
    for var, tok in reversed(tokens):
        var.reset(tok)


# --------------------------------------------------------------------------- #
# Redis 租户前缀隔离 (redis_cache._tenant_key)
# --------------------------------------------------------------------------- #
def test_redis_prefix_no_context_returns_key_unchanged():
    from agentportcore.engine.infrastructure.cache.redis_cache import _tenant_key

    assert _tenant_key("session:abc") == "session:abc"


def test_redis_prefix_with_tenant(ctx):
    from agentportcore.engine.infrastructure.cache.redis_cache import _tenant_key

    ctx(tid="tenant-alpha")
    assert _tenant_key("session:abc") == "tenant:tenant-alpha:session:abc"


def test_redis_prefix_is_idempotent(ctx):
    from agentportcore.engine.infrastructure.cache.redis_cache import _tenant_key

    ctx(tid="t1")
    assert _tenant_key("tenant:t1:foo") == "tenant:t1:foo"


def test_redis_prefix_switches_per_tenant(ctx):
    from agentportcore.engine.infrastructure.cache.redis_cache import _tenant_key

    ctx(tid="tA")
    assert _tenant_key("k").startswith("tenant:tA:")


# --------------------------------------------------------------------------- #
# MinIO 租户前缀隔离 (MinioObjectStore._tenant_key)
# --------------------------------------------------------------------------- #
def _store():
    from agentportcore.engine.infrastructure.object_store.minio_store import MinioObjectStore

    return MinioObjectStore(endpoint="localhost:9000", access_key="dummy", secret_key="dummy")


def test_minio_prefix_no_context_returns_key_unchanged():
    assert _store()._tenant_key("agents/x.yaml") == "agents/x.yaml"


def test_minio_prefix_with_tenant(ctx):
    store = _store()
    ctx(tid="tenant-beta")
    assert store._tenant_key("agents/x.yaml") == "tenant/tenant-beta/agents/x.yaml"


def test_minio_prefix_is_idempotent(ctx):
    store = _store()
    ctx(tid="t1")
    assert store._tenant_key("tenant/t1/foo") == "tenant/t1/foo"


def test_minio_prefix_disabled_by_switch(monkeypatch, ctx):
    from agentportcore.engine.config.settings import get_settings

    monkeypatch.setattr(get_settings(), "object_store_tenant_prefix_enabled", False)
    store = _store()
    ctx(tid="t1")
    assert store._tenant_key("agents/x.yaml") == "agents/x.yaml"


# --------------------------------------------------------------------------- #
# MinIO SSE 降级 (_get_sse)
# --------------------------------------------------------------------------- #
def test_minio_sse_disabled_returns_none(monkeypatch):
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "object_store_sse_enabled", False)
    monkeypatch.setattr(s, "object_store_sse_kms_key_id", "kms-1")
    assert _store()._get_sse() is None


def test_minio_sse_enabled_without_kms_id_returns_none(monkeypatch):
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "object_store_sse_enabled", True)
    monkeypatch.setattr(s, "object_store_sse_kms_key_id", None)
    assert _store()._get_sse() is None


def test_minio_sse_with_kms_id_returns_sse_object(monkeypatch):
    pytest.importorskip("minio")
    from agentportcore.engine.config.settings import get_settings
    from minio.sse import SseKMS

    s = get_settings()
    monkeypatch.setattr(s, "object_store_sse_enabled", True)
    monkeypatch.setattr(s, "object_store_sse_kms_key_id", "kms-prod-001")
    sse = _store()._get_sse()
    assert sse is not None
    assert isinstance(sse, SseKMS)


# --------------------------------------------------------------------------- #
# PG RLS 上下文注入 (_apply_rls_context)
# --------------------------------------------------------------------------- #
def _fake_pg_session(dialect: str = "postgresql") -> MagicMock:
    sess = MagicMock()
    sess.bind.dialect.name = dialect
    sess.execute = AsyncMock()
    return sess


def _calls(sess) -> list[tuple[str, dict]]:
    """从 mock session 提取 execute 调用的 (sql_text, params)."""
    out = []
    for c in sess.execute.call_args_list:
        clause = c.args[0]
        params = c.args[1] if len(c.args) > 1 else {}
        out.append((getattr(clause, "text", str(clause)), params))
    return out


def test_rls_explicit_uid_injects_current_user():
    from agentportcore.engine.infrastructure.postgres.database import _apply_rls_context

    sess = _fake_pg_session()
    asyncio.run(_apply_rls_context(sess, "user-9"))
    calls = _calls(sess)
    assert any("current_user" in txt and params.get("uid") == "user-9" for txt, params in calls)


def test_rls_no_context_does_not_inject():
    from agentportcore.engine.infrastructure.postgres.database import _apply_rls_context

    sess = _fake_pg_session()
    asyncio.run(_apply_rls_context(sess, None))
    sess.execute.assert_not_called()


def test_rls_non_pg_does_not_inject(ctx):
    from agentportcore.engine.infrastructure.postgres.database import _apply_rls_context

    sess = _fake_pg_session(dialect="sqlite")
    ctx(uid="u1", tid="t1")
    asyncio.run(_apply_rls_context(sess, None))
    sess.execute.assert_not_called()


def test_rls_disabled_by_switch(monkeypatch, ctx):
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.infrastructure.postgres.database import _apply_rls_context

    monkeypatch.setattr(get_settings(), "rls_auto_inject_enabled", False)
    sess = _fake_pg_session()
    ctx(uid="u1", tid="t1")
    asyncio.run(_apply_rls_context(sess, None))
    sess.execute.assert_not_called()


def test_rls_tenant_injects_current_tenant_and_search_path(monkeypatch, ctx):
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.infrastructure.postgres.database import _apply_rls_context

    monkeypatch.setattr(get_settings(), "schema_isolation_enabled", True)
    sess = _fake_pg_session()
    ctx(tid="t1")
    asyncio.run(_apply_rls_context(sess, None))
    calls = _calls(sess)
    texts = [t for t, _ in calls]
    assert any("current_tenant" in t for t in texts)
    assert any("search_path" in t for t in texts)


def test_rls_user_from_contextvar_injects_current_user(ctx):
    from agentportcore.engine.infrastructure.postgres.database import _apply_rls_context

    sess = _fake_pg_session()
    ctx(uid="user-from-ctx")
    asyncio.run(_apply_rls_context(sess, None))
    calls = _calls(sess)
    assert any("current_user" in txt and params.get("uid") == "user-from-ctx" for txt, params in calls)