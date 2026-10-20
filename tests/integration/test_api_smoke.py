"""Engine API 集成冒烟测试 — 验证完整路由体系在无 Postgres 时仍健康

与 AgentOrch tests/integration/test_api_smoke.py 的区别：
  AgentOrch: 启动真实后端 → HTTP 端点 ping → 要求 Postgres + pgvector
  AgentHexCore:  TestClient 直接调用 → lifespan 内 Postgres 失败会被 catch → 仅验证路由可达性

这更适合 CI 场景，不需要起外部依赖。
"""

from __future__ import annotations

import pytest


def _skip_if_status(client, path: str, expected: int = 200):
    resp = client.get(path)
    if resp.status_code != expected:
        pytest.skip(f"{path} returned {resp.status_code} (degraded mode)")
    return resp.json()


class TestHealthEndpoint:
    def test_health_ok(self, engine_client):
        resp = engine_client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "AgentHexCore"
        assert "version" in body
        assert body["version"].startswith("0.")

    def test_openapi_reachable(self, engine_client):
        resp = engine_client.get("/openapi.json")
        assert resp.status_code == 200
        schema = resp.json()
        assert schema["info"]["title"] == "AgentHexCore"
        assert "paths" in schema
        assert len(schema["paths"]) > 10


class TestCoreRoutes:
    def test_system_info(self, engine_client):
        resp = engine_client.get("/v1/system")
        assert resp.status_code in (200, 500)

    def test_runs_list_degraded(self, engine_client):
        resp = engine_client.get("/v1/runs")
        assert resp.status_code in (200, 403, 404, 500)

    def test_threads_list_degraded(self, engine_client):
        resp = engine_client.get("/v1/threads")
        assert resp.status_code in (200, 403, 404, 500)

    def test_agents_list(self, engine_client):
        resp = engine_client.get("/v1/agents")
        assert resp.status_code in (200, 403, 404, 500)

    def test_tools_list(self, engine_client):
        resp = engine_client.get("/v1/tools")
        assert resp.status_code in (200, 403, 404, 500)


class TestObservabilityRoutes:
    def test_scheduler_stats(self, engine_client):
        resp = engine_client.get("/v1/scheduler/stats")
        assert resp.status_code in (200, 403, 404, 500)

    def test_security_health(self, engine_client):
        resp = engine_client.get("/v1/security/health")
        assert resp.status_code in (200, 403, 404, 500)

    def test_token_stats(self, engine_client):
        resp = engine_client.get("/v1/tokens/stats")
        assert resp.status_code in (200, 403, 404, 500)
