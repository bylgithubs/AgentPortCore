"""动态域细粒度 Port REST API E2E — 走 FastAPI TestClient 验证完整 HTTP 链路。

每个测试前 reset DynamicPortBundle 单例 + 清空所有 _DictKV 内部存储,
避免测试间状态污染。
"""

import os
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "engine" / "src"))

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite://")


@pytest.fixture(autouse=True)
def _reset_bundle():
    import agentportcore.engine.domain.dynamic.services.circuit_breaker_store as _cb_store
    import agentportcore.engine.domain.dynamic.services.port_group_impl as _pg

    _pg._dynamic_bundle_singleton = None

    fresh = _pg.DynamicPortBundle()
    _pg._dynamic_bundle_singleton = fresh

    yield

    _pg._dynamic_bundle_singleton = None


@pytest.fixture()
def api_client():
    from agentportcore.engine.server.main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


def _uniq(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# ═══════════════════════════════════════════════════════════
# Planning Port API
# ═══════════════════════════════════════════════════════════


class TestPlanningPortAPI:
    def test_plan_state_lifecycle(self, api_client):
        plan = _uniq("plan")
        resp = api_client.get(f"/v1/plans/{plan}/state")
        assert resp.status_code == 200
        assert resp.json()["state"] == "pending"

        resp = api_client.put(f"/v1/plans/{plan}/state?state=executing")
        assert resp.status_code == 200
        assert resp.json()["updated"] is True

        resp = api_client.get(f"/v1/plans/{plan}/state")
        assert resp.status_code == 200
        assert resp.json()["state"] == "executing"

    def test_insert_step(self, api_client):
        plan = _uniq("plan")
        body = {"step": {"name": "research", "agent": "r1"}}
        resp = api_client.post(f"/v1/plans/{plan}/steps", json=body)
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["step_id"] is not None

    def test_delete_step_nonexistent_returns_404(self, api_client):
        plan = _uniq("plan")
        resp = api_client.delete(f"/v1/plans/{plan}/steps/ghost-id")
        assert resp.status_code == 404

    def test_insert_then_replace_then_delete(self, api_client):
        plan = _uniq("plan")
        body = {"step": {"name": "tmp"}}
        sid = api_client.post(f"/v1/plans/{plan}/steps", json=body).json()["step_id"]

        body2 = {"step": {"name": "replaced"}}
        repl = api_client.put(f"/v1/plans/{plan}/steps/{sid}", json=body2)
        assert repl.status_code == 200
        assert repl.json()["success"] is True

        dele = api_client.delete(f"/v1/plans/{plan}/steps/{sid}")
        assert dele.status_code == 200
        assert dele.json()["success"] is True

    def test_reorder_steps(self, api_client):
        plan = _uniq("plan")
        s1 = api_client.post(f"/v1/plans/{plan}/steps", json={"step": {"name": "a"}}).json()["step_id"]
        s2 = api_client.post(f"/v1/plans/{plan}/steps", json={"step": {"name": "b"}}).json()["step_id"]
        s3 = api_client.post(f"/v1/plans/{plan}/steps", json={"step": {"name": "c"}}).json()["step_id"]

        resp = api_client.put(
            f"/v1/plans/{plan}/steps/reorder",
            json={"new_order": [s3, s1, s2]},
        )
        assert resp.status_code == 200
        assert resp.json()["updated"] is True


# ═══════════════════════════════════════════════════════════
# Collaboration Port API
# ═══════════════════════════════════════════════════════════


class TestCollaborationPortAPI:
    def test_write_then_read(self, api_client):
        run = _uniq("run")
        resp = api_client.post(
            f"/v1/shared-context/{run}",
            json={"key": "topic", "value": "AI", "writer": "agent-a"},
        )
        assert resp.status_code == 200
        assert resp.json()["written"] is True

        resp = api_client.get(f"/v1/shared-context/{run}", params={"key": "topic"})
        assert resp.status_code == 200
        assert resp.json()["value"] == "AI"

    def test_read_all_entries(self, api_client):
        run = _uniq("run")
        api_client.post(f"/v1/shared-context/{run}", json={"key": "k1", "value": 1, "writer": "x"})
        api_client.post(f"/v1/shared-context/{run}", json={"key": "k2", "value": 2, "writer": "y"})
        resp = api_client.get(f"/v1/shared-context/{run}")
        assert resp.status_code == 200
        all_e = resp.json()["all_entries"]
        assert "k1" in all_e and "k2" in all_e

    def test_version_conflict_rejected(self, api_client):
        run = _uniq("run")
        api_client.post(
            f"/v1/shared-context/{run}",
            json={"key": "counter", "value": 1, "writer": "a"},
        )
        resp = api_client.post(
            f"/v1/shared-context/{run}",
            json={"key": "counter", "value": 99, "writer": "b", "expected_version": 0},
        )
        assert resp.status_code == 200
        assert resp.json()["written"] is False


# ═══════════════════════════════════════════════════════════
# Intervention Port API
# ═══════════════════════════════════════════════════════════


class TestInterventionPortAPI:
    def test_rollback_unknown_plan_returns_success_false(self, api_client):
        resp = api_client.post(
            "/v1/rollback",
            json={"plan_id": "ghost-plan", "checkpoint": "cp1"},
        )
        assert resp.status_code == 200
        assert resp.json()["success"] is False

    def test_trace_nonexistent_session_returns_empty(self, api_client):
        resp = api_client.get("/v1/execution-trace/session-ghost")
        assert resp.status_code == 200
        assert resp.json()["trace"] == {}
