"""Router 层集成测试（真实 Postgres 驱动，端到端覆盖 handler 主体与分支）。

设计原则:
  * 直连 ``agentportcore.engine.server.main:app`` 的 FastAPI TestClient，不 mock adapter /
    repository，让 router handler 主体在真实 DB 上真实执行——覆盖率反映的是可复现的
    生产行为，而非打桩出来的假象。
  * 全部用例零副作用: 只读 GET，或触发参数校验失败（422）的空体 POST，不持久化任何数据，
    不污染共享开发库，可任意重复运行。
  * 仅在 Postgres 可用时运行；无 PG 时整模块跳过，保证「默认零外部依赖全绿」。

覆盖维度:
  * 200 成功路径: knowledge / flows / tools / swarm / dag_canvas(v3) / platform /
    observability 等 router 的列表与查询 handler。
  * 401 鉴权分支: 未携带凭证访问受保护端点。
  * 404 资源缺失 / 未知路由分支。
  * 422 参数校验分支: 同时覆盖 main.py 的 validation_exception_handler 与
    _translate_pydantic_msg。
  * 503 降级分支: /health/ready 在调度器未就绪时返回 degraded。
"""
from __future__ import annotations

import asyncio
import os

import pytest
from fastapi.testclient import TestClient


def _postgres_available() -> bool:
    """探测 engine 配置的 Postgres 是否可连接（短超时，失败即跳过本模块）。"""
    url = os.environ.get("AGENTPORTCORE_DB_URL") or os.environ.get("DATABASE_URL") or ""
    if not (url.startswith("postgresql") or url.startswith("postgres")):
        return False
    try:
        from sqlalchemy import make_url

        u = make_url(url.replace("+asyncpg", "").replace("+psycopg", ""))
        import asyncpg

        async def _try() -> None:
            conn = await asyncpg.connect(
                host=u.host or "localhost",
                port=u.port or 5432,
                user=u.username or "postgres",
                password=u.password or "",
                database=u.database or "postgres",
                timeout=3,
            )
            await conn.close()

        asyncio.run(_try())
        return True
    except Exception:
        return False


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _postgres_available(), reason="Postgres not available"),
]


@pytest.fixture(scope="session")
def client():
    from agentportcore.engine.server.main import app

    return TestClient(app, raise_server_exceptions=False)


# ── 200: 公开只读端点（真实数据，覆盖各 router handler 主体） ──────────────
PUBLIC_200_GET = [
    "/health",
    "/health/live",
    "/v1/knowledge/kbs",
    "/v1/flows",
    "/v1/tools",
    "/v1/swarm/status",
    "/v1/swarm/agents",
    "/v1/swarm/federation",
    "/v1/swarm/canary",
    "/v1/swarm/checkpoints",
    "/v3/dag/canvas/smoke-run",
    "/v3/supervisor/timeline/smoke-run",
    "/v3/plan/diff/smoke-run",
    "/v3/wave/gantt/smoke-run",
    "/v3/reflection/insights/smoke-run",
    "/v1/security/health",
    "/v1/skills",
    "/v1/manifests",
    "/v1/webhooks/subscriptions",
    "/v1/protocol",
    "/v1/memory/status",
    "/v1/hitl/approvals",
    "/v1/hitl/snapshot",
    "/v1/otel/step-spans",
    "/v1/metrics",
    "/v1/slo",
    "/v1/slo/breaches",
    "/v1/system",
    "/v1/tool-health",
]


@pytest.mark.parametrize("path", PUBLIC_200_GET)
def test_public_read_endpoints_return_200(client, path):
    resp = client.get(path)
    assert resp.status_code == 200, f"{path} -> {resp.status_code}: {resp.text[:200]}"


def test_health_ready_degraded_or_ok(client):
    # 调度器未在测试进程中常驻运行时，ready 走 degraded(503) 分支；就绪则 200。
    resp = client.get("/health/ready")
    assert resp.status_code in (200, 503)


# ── 401: 鉴权分支（无凭证访问受保护端点） ──────────────────────────────────
AUTH_401_GET = [
    "/v1/admin/stats",
    "/v1/config",
    "/v1/scheduler/stats",
    "/v1/audit/events",
    "/v1/audit/security",
    "/v1/tokens/stats",
    "/v1/parallel-groups",
    "/v1/agent-prompts",
    "/v1/admin/users",
]


@pytest.mark.parametrize("path", AUTH_401_GET)
def test_protected_endpoints_require_auth(client, path):
    resp = client.get(path)
    assert resp.status_code == 401, f"{path} -> {resp.status_code}"


# ── 404: 资源缺失 / 未知路由分支 ──────────────────────────────────────────
def test_knowledge_kb_not_found(client):
    resp = client.get("/v1/knowledge/kbs/nonexistent-kb-id-xyz")
    assert resp.status_code == 404


def test_unknown_route_returns_404(client):
    resp = client.get("/v1/__definitely_not_a_route__")
    assert resp.status_code == 404
    assert resp.json().get("code") == "HTTP_404"


# ── 懒创建契约: 尚未落库的 thread 读消息返回 200 空列表 (非 404) ───────────
def test_list_messages_lazy_thread_returns_empty(client):
    """thread 采用懒创建 (首条消息才落库), 读消息时会话可能尚不存在.
    此时应返回 200 空列表而非 404, 避免前端并发加载历史产生误报与审计噪音."""
    from types import SimpleNamespace

    from agentportcore.engine.server.deps.auth import get_current_user

    fake_user = SimpleNamespace(uid="test-lazy-thread-user", role="member", tenant_id="global")
    app = client.app
    app.dependency_overrides[get_current_user] = lambda: fake_user
    try:
        resp = client.get("/v1/threads/thread-product-a-lazy-notexist-xyz123/messages")
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"messages": []}
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ── 422: 参数校验分支（覆盖 main.py validation_exception_handler） ─────────
VALIDATION_422_POST = [
    "/v1/knowledge/kbs",
    "/v1/auth/login",
    "/v1/orchestrator/assess",
    "/v1/flows",
]


@pytest.mark.parametrize("path", VALIDATION_422_POST)
def test_empty_body_triggers_validation_error(client, path):
    resp = client.post(path, json={})
    assert resp.status_code == 422, f"{path} -> {resp.status_code}: {resp.text[:200]}"
    body = resp.json()
    assert body.get("code") == "VALIDATION_ERROR"
    assert body.get("detail")  # 至少一条校验错误明细


# ── 载荷形态断言：确认 handler 真实执行（非缓存/空转） ─────────────────────
def test_knowledge_list_payload_shape(client):
    resp = client.get("/v1/knowledge/kbs")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_tools_list_payload_shape(client):
    resp = client.get("/v1/tools")
    assert resp.status_code == 200
    assert "tools" in resp.json()


def test_flows_list_payload_shape(client):
    resp = client.get("/v1/flows")
    assert resp.status_code == 200
    assert "flows" in resp.json()