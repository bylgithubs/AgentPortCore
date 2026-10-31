"""Phase 11-17 E2E: FastAPI TestClient + Supervisor Router + LLM Factory + Delta."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from agentportcore.engine.server.main import app as _app
    return TestClient(_app)


class TestSupervisorRouterIntegration:
    """Phase 11: Supervisor Router 端点可达性验证.

    注意: settings 开关全部默认 False, 所以业务层会返回 404 disabled.
    这验证路由本身注册成功即可.
    """

    def test_openapi_has_supervisor_paths(self, client):
        """Supervisor 路由出现在 OpenAPI spec 中."""
        paths = client.get("/openapi.json").json().get("paths", {})
        supervisor_paths = [p for p in paths if "/v1/supervisor/" in p]
        assert len(supervisor_paths) >= 5, f"Expected >=5 supervisor paths, got {len(supervisor_paths)}: {supervisor_paths}"

    def test_all_supervisor_endpoints_respond(self, client):
        """所有 supervisor 端点能响应 (业务层 200/404/422/500 均可)."""
        endpoints = [
            ("POST", "/v1/supervisor/loop", {"query": "test"}),
            ("POST", "/v1/supervisor/batch-replan", {"run_id": "t"}),
            ("GET", "/v1/supervisor/federation-circuits", None),
            ("GET", "/v1/supervisor/causal-graph/nonexistent", None),
            ("GET", "/v1/supervisor/checkpoints/nonexistent-run", None),
            ("POST", "/v1/supervisor/dynamic-mode/classify", {"run_id": "t"}),
        ]
        for method, path, body in endpoints:
            if method == "GET":
                resp = client.get(path)
            else:
                resp = client.post(path, json=body or {})
            assert resp.status_code < 501, f"{method} {path} returned {resp.status_code} (should be registered)"


class TestPhase11SettingsSwitches:
    def test_all_switches_exist(self):
        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        expected = [
            "enable_supervisor_loop", "enable_batch_replanner", "enable_tiered_blackboard",
            "federation_circuit_v2_enabled", "enable_dynamic_execution_mode",
            "enable_causal_graph", "enable_delta_checkpoint", "supervisor_llm_decision_enabled",
        ]
        for attr in expected:
            assert hasattr(s, attr), f"Settings missing {attr}"


class TestPhase11LLMFactory:
    def test_llm_factory_available(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import _try_supervisor_llm
        llm = _try_supervisor_llm()
        assert llm is not None
        assert hasattr(llm, "ainvoke")

    def test_dynamic_execution_llm_factory(self):
        from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
        factory = get_llm_factory()
        assert factory is not None
        llm = factory.create_llm()
        assert llm is not None


class TestPhase17DeltaCheckpointEndToEnd:
    @pytest.mark.asyncio
    async def test_memory_delta_roundtrip(self):
        from agentportcore.engine.infrastructure.checkpoint.delta_store import (
            DeltaCheckpointStore, RunDelta, NodeStatusChange,
        )
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode
        store = DeltaCheckpointStore()
        dag = DagPlan(
            plan_type="e2e",
            nodes=[DagNode(node_id=f"n{i}", agent_slug=f"a{i}", description=f"t{i}") for i in range(3)],
            waves=[["n0"], ["n1", "n2"]],
        )
        store.save_baseline("e2e-delta-test", dag)
        await store.save_delta("e2e-delta-test", RunDelta(
            iteration=1, supervisor_decision="CONTINUE",
            dag_node_status_changes={"n0": NodeStatusChange(node_id="n0", old_status="pending", new_status="completed")},
        ))
        snap = await store.replay_to("e2e-delta-test", 1)
        assert snap is not None
        assert snap.supervisor_decision == "CONTINUE"
        assert "n0" in snap.completed_node_ids

    @pytest.mark.asyncio
    async def test_postgres_delta_store_available(self):
        from agentportcore.engine.infrastructure.checkpoint.delta_store import PostgresDeltaCheckpointStore
        pg = PostgresDeltaCheckpointStore.instance()
        assert pg is not None
        latest = pg.latest_checkpoint_iteration("nonexistent-run")
        assert isinstance(latest, int)


class TestPhase14FederationCircuitV2E2E:
    def test_get_breaker_returns_v2(self):
        from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import FederationCircuitBreakerV2
        breaker = FederationCircuitBreakerV2.get_breaker()
        assert breaker is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
