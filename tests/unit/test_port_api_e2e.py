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

os.environ["AGENTPORTCORE_DB_URL"] = "sqlite+aiosqlite://"
os.environ["AGENTPORTCORE_DATABASE_URL"] = "sqlite+aiosqlite://"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite://"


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

    def test_trace_with_data_returns_entries(self, api_client):
        from agentportcore.engine.domain.dynamic.services import port_group_impl as _pg

        bundle = _pg._dynamic_bundle_singleton
        traces = getattr(bundle.intervention, "_traces", None)
        assert traces is not None, "InterventionPortImpl missing _traces"

        session_id = _uniq("trace-sess")
        traces[session_id] = {
            "total_duration_ms": 1234,
            "wave_count": 2,
            "node_count": 3,
            "failed_node_count": 0,
            "failed_nodes": [],
            "trace_entries": [{"node_id": "n1", "status": "ok"}],
        }

        resp = api_client.get(f"/v1/execution-trace/{session_id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == session_id
        assert body["trace"]["total_duration_ms"] == 1234
        assert body["trace"]["wave_count"] == 2
        assert len(body["trace"]["trace_entries"]) == 1

    def test_rollback_known_plan_returns_success_true(self, api_client):
        from agentportcore.engine.domain.dynamic.services import port_group_impl as _pg

        bundle = _pg._dynamic_bundle_singleton
        traces = getattr(bundle.intervention, "_traces", None)
        assert traces is not None

        plan_id = _uniq("plan-rb")
        traces[f"{plan_id}-cp1"] = {"trace": "data1"}
        traces[f"{plan_id}-cp2"] = {"trace": "data2"}
        other_id = _uniq("other-plan")
        traces[f"{other_id}-cp1"] = {"trace": "data3"}

        resp = api_client.post(
            "/v1/rollback",
            json={"plan_id": plan_id, "checkpoint": "cp1"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["plan_id"] == plan_id
        assert body["checkpoint"] == "cp1"

        assert f"{plan_id}-cp1" not in traces
        assert f"{plan_id}-cp2" not in traces
        assert f"{other_id}-cp1" in traces


class TestAgentConfigAPI:
    def _uniq_user(self):
        import uuid as _u
        return f"t-{_u.uuid4().hex[:6]}-user"

    def test_create_instance(self, api_client):
        tenant = self._uniq_user()
        slug = _uniq("cfg")
        resp = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug,
            "tenant_id": tenant,
            "owner_user_id": tenant,
            "config_overrides": {"temperature": 0.7},
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["manifest_slug"] == slug
        assert body["version"] == "1.0.0"
        assert "instance_id" in body

    def test_update_occ_conflict_returns_409(self, api_client):
        tenant = self._uniq_user()
        slug = _uniq("cfg-occurs")
        create = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug,
            "tenant_id": tenant,
            "owner_user_id": tenant,
            "config_overrides": {"k": "v1"},
        })
        instance_id = create.json()["instance_id"]

        update_resp = api_client.put(f"/v1/agent-configs/{instance_id}", json={
            "config_overrides": {"k": "v2"},
            "expected_version": "9.9.9",
        })
        assert update_resp.status_code == 409
        assert "version" in update_resp.json()["detail"].lower()

    def test_update_correct_version_succeeds(self, api_client):
        tenant = self._uniq_user()
        slug = _uniq("cfg-ok")
        create = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug,
            "tenant_id": tenant,
            "owner_user_id": tenant,
            "config_overrides": {"k": "v1"},
        })
        instance_id = create.json()["instance_id"]
        first_version = create.json()["version"]

        update = api_client.put(f"/v1/agent-configs/{instance_id}", json={
            "config_overrides": {"k": "v2"},
            "expected_version": first_version,
        })
        assert update.status_code == 200
        assert update.json()["version"] != first_version

    def test_delete_instance(self, api_client):
        tenant = self._uniq_user()
        slug = _uniq("cfg-del")
        create = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug,
            "tenant_id": tenant,
            "owner_user_id": tenant,
        })
        instance_id = create.json()["instance_id"]
        delete = api_client.delete(f"/v1/agent-configs/{instance_id}")
        assert delete.status_code == 200
        assert delete.json()["deleted"] is True

        get = api_client.get(f"/v1/agent-configs/{instance_id}")
        assert get.status_code == 404

    def test_list_visible_acl(self, api_client):
        tenant = self._uniq_user()
        mine = self._uniq_user()
        other = self._uniq_user()

        slug1 = _uniq("vis-a")
        slug2 = _uniq("vis-b")
        slug3 = _uniq("vis-c")

        api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug1, "tenant_id": tenant, "owner_user_id": mine,
        })
        inst2 = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug2, "tenant_id": tenant, "owner_user_id": mine,
        }).json()["instance_id"]
        inst3 = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug3, "tenant_id": tenant, "owner_user_id": other,
        }).json()["instance_id"]

        api_client.post(f"/v1/agent-configs/{inst2}/share", json={
            "subject_type": "tenant", "subject_id": tenant, "role": "viewer",
        })
        api_client.post(f"/v1/agent-configs/{inst3}/share", json={
            "subject_type": "tenant", "subject_id": tenant, "role": "viewer",
        })

        resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": mine, "department_id": "",
        })
        assert resp.status_code == 200
        slugs = {i["manifest_slug"] for i in resp.json()}
        assert slugs == {slug1, slug2, slug3}

        stranger = self._uniq_user()
        resp2 = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": stranger, "department_id": "",
        })
        assert resp2.status_code == 200
        slugs2 = {i["manifest_slug"] for i in resp2.json()}
        assert slugs2 == {slug2, slug3}

    def test_share_tenant_all_same_tenant_visible(self, api_client):
        tenant = self._uniq_user()
        owner = self._uniq_user()
        slug = _uniq("tenant-vis")
        inst_id = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug, "tenant_id": tenant, "owner_user_id": owner,
        }).json()["instance_id"]
        api_client.post(f"/v1/agent-configs/{inst_id}/share", json={
            "subject_type": "tenant", "subject_id": tenant, "role": "viewer",
        })

        same_tenant_stranger = self._uniq_user()
        resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": same_tenant_stranger, "department_id": "",
        })
        assert resp.status_code == 200
        assert slug in {i["manifest_slug"] for i in resp.json()}

    def test_share_tenant_cross_tenant_not_visible(self, api_client):
        tenant_a = self._uniq_user()
        tenant_b = self._uniq_user()
        owner = self._uniq_user()
        slug = _uniq("tenant-cross")
        inst_id = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug, "tenant_id": tenant_a, "owner_user_id": owner,
        }).json()["instance_id"]
        api_client.post(f"/v1/agent-configs/{inst_id}/share", json={
            "subject_type": "tenant", "subject_id": tenant_a, "role": "viewer",
        })

        resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant_b, "user_id": self._uniq_user(), "department_id": "",
        })
        assert resp.status_code == 200
        assert slug not in {i["manifest_slug"] for i in resp.json()}

    def test_share_department_visible_to_member(self, api_client):
        tenant = self._uniq_user()
        owner = self._uniq_user()
        dept_a = _uniq("dept-a")
        dept_b = _uniq("dept-b")
        slug = _uniq("dept-vis")

        inst_id = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug, "tenant_id": tenant, "owner_user_id": owner,
        }).json()["instance_id"]
        api_client.post(f"/v1/agent-configs/{inst_id}/share", json={
            "subject_type": "department", "subject_id": dept_a, "role": "viewer",
        })

        member_resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": self._uniq_user(), "department_id": dept_a,
        })
        assert slug in {i["manifest_slug"] for i in member_resp.json()}

        outsider_resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": self._uniq_user(), "department_id": dept_b,
        })
        assert slug not in {i["manifest_slug"] for i in outsider_resp.json()}

    def test_share_department_requires_nonempty_department_id(self, api_client):
        tenant = self._uniq_user()
        owner = self._uniq_user()
        dept = _uniq("dept-empty")
        slug = _uniq("dept-emp")

        inst_id = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug, "tenant_id": tenant, "owner_user_id": owner,
        }).json()["instance_id"]
        api_client.post(f"/v1/agent-configs/{inst_id}/share", json={
            "subject_type": "department", "subject_id": dept, "role": "viewer",
        })

        empty_resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": self._uniq_user(), "department_id": "",
        })
        assert slug not in {i["manifest_slug"] for i in empty_resp.json()}

    def test_share_private_only_owner_sees(self, api_client):
        tenant = self._uniq_user()
        owner = self._uniq_user()
        allowed = self._uniq_user()
        stranger = self._uniq_user()
        slug = _uniq("priv-vis")

        inst_id = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug, "tenant_id": tenant, "owner_user_id": owner,
        }).json()["instance_id"]
        api_client.post(f"/v1/agent-configs/{inst_id}/share", json={
            "subject_type": "user", "subject_id": allowed, "role": "viewer",
        })

        owner_resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": owner, "department_id": "",
        })
        assert slug in {i["manifest_slug"] for i in owner_resp.json()}

        allowed_resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": allowed, "department_id": "",
        })
        assert slug in {i["manifest_slug"] for i in allowed_resp.json()}

        stranger_resp = api_client.post("/v1/agent-configs/list-visible", json={
            "tenant_id": tenant, "user_id": stranger, "department_id": "",
        })
        assert slug not in {i["manifest_slug"] for i in stranger_resp.json()}

    def test_resolve_context(self, api_client):
        tenant = self._uniq_user()
        slug = _uniq("ctx")
        create = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug,
            "tenant_id": tenant,
            "owner_user_id": tenant,
            "config_overrides": {"temperature": 0.9},
        })
        instance_id = create.json()["instance_id"]

        resp = api_client.post(f"/v1/agent-configs/{instance_id}/resolve-context")
        assert resp.status_code == 200
        body = resp.json()
        assert body["temperature"] == 0.9
        assert "system_prompt" in body
        assert body["max_tokens"] is not None

    def test_set_default(self, api_client):
        tenant = self._uniq_user()
        slug = _uniq("def")
        create = api_client.post("/v1/agent-configs", json={
            "manifest_slug": slug,
            "tenant_id": tenant,
            "owner_user_id": tenant,
        })
        instance_id = create.json()["instance_id"]

        resp = api_client.put(
            f"/v1/agent-configs/{instance_id}/set-default",
            params={"tenant_id": tenant, "instance_id": instance_id},
        )
        assert resp.status_code == 200

    def test_get_nonexistent_returns_404(self, api_client):
        resp = api_client.get("/v1/agent-configs/ghost-instance-id")
        assert resp.status_code == 404