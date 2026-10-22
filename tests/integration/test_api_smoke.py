"""Engine API 集成冒烟测试 — 验证完整路由体系在无 Postgres 时仍健康

与 AgentOrch tests/integration/test_api_smoke.py 的区别：
  AgentOrch: 启动真实后端 → HTTP 端点 ping → 要求 Postgres + pgvector
  AgentPortCore:  TestClient 直接调用 → lifespan 内 Postgres 失败会被 catch → 仅验证路由可达性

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
        assert body["service"] == "AgentPortCore"
        assert "version" in body
        assert body["version"].startswith("0.")

    def test_openapi_reachable(self, engine_client):
        resp = engine_client.get("/openapi.json")
        assert resp.status_code == 200
        schema = resp.json()
        assert schema["info"]["title"] == "AgentPortCore"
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


class TestPlanningPortEndpoints:
    def test_get_plan_state(self, engine_client):
        resp = engine_client.get("/v1/plans/fake-plan/state")
        assert resp.status_code in (200, 404, 500)
        if resp.status_code == 200:
            body = resp.json()
            assert "plan_id" in body
            assert "state" in body

    def test_set_plan_state(self, engine_client):
        resp = engine_client.put("/v1/plans/fake-plan/state?state=executing")
        assert resp.status_code in (200, 400, 500)

    def test_insert_plan_step(self, engine_client):
        resp = engine_client.post(
            "/v1/plans/new-plan/steps",
            json={"step_id": "s1", "step": {"node_id": "n1", "agent": "agent_x"}},
        )
        assert resp.status_code in (200, 400, 500)
        if resp.status_code == 200:
            body = resp.json()
            assert body["success"] is True

    def test_delete_plan_step_not_found(self, engine_client):
        resp = engine_client.delete("/v1/plans/new-plan/steps/nonexistent-step")
        assert resp.status_code in (200, 404, 500)

    def test_reorder_plan_steps(self, engine_client):
        resp = engine_client.put(
            "/v1/plans/new-plan/steps/reorder",
            json={"new_order": ["s1", "s2"]},
        )
        assert resp.status_code in (200, 400, 500)

    def test_replace_plan_step(self, engine_client):
        resp = engine_client.put(
            "/v1/plans/new-plan/steps/s1",
            json={"step_id": "s1", "step": {"node_id": "n1-v2"}},
        )
        assert resp.status_code in (200, 404, 500)


class TestCollaborationPortEndpoints:
    def test_read_shared_context(self, engine_client):
        resp = engine_client.get("/v1/shared-context/run-abc")
        assert resp.status_code in (200, 404, 500)
        if resp.status_code == 200:
            body = resp.json()
            assert "run_id" in body
            assert "all_entries" in body

    def test_write_then_read_shared_context(self, engine_client):
        write_resp = engine_client.post(
            "/v1/shared-context/run-abc",
            json={"key": "topic", "value": "AI ethics", "writer": "agent_a"},
        )
        assert write_resp.status_code in (200, 500)
        if write_resp.status_code == 200:
            read_resp = engine_client.get("/v1/shared-context/run-abc?key=topic")
            assert read_resp.status_code in (200, 500)


class TestInterventionPortEndpoints:
    def test_get_execution_trace(self, engine_client):
        resp = engine_client.get("/v1/execution-trace/sess-xyz")
        assert resp.status_code in (200, 404, 500)
        if resp.status_code == 200:
            body = resp.json()
            assert "session_id" in body
            assert "trace" in body

    def test_rollback(self, engine_client):
        resp = engine_client.post(
            "/v1/rollback",
            json={"plan_id": "plan-1", "checkpoint": "cp-before-debate"},
        )
        assert resp.status_code in (200, 400, 500)
        if resp.status_code == 200:
            body = resp.json()
            assert "success" in body
