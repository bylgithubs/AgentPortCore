"""Phase 11-17 Integration: 所有开关启用的端到端验证."""
from __future__ import annotations

import pytest

from agentportcore.engine.config.settings import Settings, get_settings
from agentportcore.engine.domain.entities.causal import CausalGraph, CausalEdgeType
from agentportcore.engine.domain.entities.dag import DagNodePatch, DagPlanPatch, DagPlan, DagNode
from agentportcore.engine.domain.entities.supervisor import (
    PlannerAgentSupervisorState, WaveStepResult, BatchReplanRequest, BatchReplanResult,
)
from agentportcore.engine.domain.dynamic.services.tiered_blackboard import TieredBlackboard
from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import FederationCircuitBreakerV2
from agentportcore.engine.infrastructure.checkpoint.delta_store import (
    DeltaCheckpointStore, RunDelta, NodeStatusChange,
)


@pytest.fixture(autouse=True)
def _enable_all_phases(monkeypatch):
    _phase_switches = [
        "enable_supervisor_loop", "enable_batch_replanner", "enable_tiered_blackboard",
        "federation_circuit_v2_enabled", "enable_dynamic_execution_mode",
        "enable_causal_graph", "enable_delta_checkpoint", "enable_supervisor_delta_checkpoint",
    ]
    for attr in _phase_switches:
        try:
            monkeypatch.setattr(Settings, attr, True, raising=False)
        except Exception:
            pass
    # 清除 get_settings 缓存
    try:
        from agentportcore.engine.config import settings as _settings_mod
        _settings_mod._cached_settings = None
    except Exception:
        pass
    yield


class TestSettingsSwitchesIntegrated:
    def test_phase11_17_switches_exist(self):
        s = get_settings()
        expected = [
            "enable_supervisor_loop", "enable_batch_replanner", "enable_tiered_blackboard",
            "federation_circuit_v2_enabled", "enable_dynamic_execution_mode",
            "enable_causal_graph", "enable_delta_checkpoint",
        ]
        for attr in expected:
            assert hasattr(s, attr), f"Settings missing {attr}"


class TestCausalGraphDagPlanRoundtrip:
    def test_causal_to_dag_roundtrip(self):
        cg = CausalGraph()
        for nid in ["a", "b", "c", "d"]:
            cg.add_node(nid)
        cg.add_edge("a", "b", "depends_on")
        cg.add_edge("b", "c", "depends_on")
        cg.add_edge("c", "b", "feedback_loop")
        cg.add_edge("a", "d", "fallback")

        dag = cg.to_dag_plan()
        assert len(dag.nodes) == 4
        assert len(dag.waves) >= 2

    def test_causal_unconditional_loop_detected(self):
        cg = CausalGraph()
        for nid in ["x", "y", "z"]:
            cg.add_node(nid)
        cg.add_edge("x", "y", "depends_on")
        cg.add_edge("y", "z", "depends_on")
        cg.add_edge("z", "x", "depends_on")
        cg.add_edge("x", "x", "depends_on")
        loops = cg.detect_unconditional_loop()
        assert len(loops) >= 2


class TestDagPlanPatchIntegrated:
    def test_patch_apply_and_merge(self):
        dag = DagPlan(
            plan_type="test",
            nodes=[DagNode(node_id=f"n{i}", agent_slug=f"a{i}", description=f"t{i}") for i in range(5)],
            waves=[["n0"], ["n1", "n2"], ["n3", "n4"]],
        )
        patch1 = DagPlanPatch(
            modified_nodes={"n1": DagNodePatch(node_id="n1", status="failed", error="err1")},
            removed_node_ids=["n2"],
            replan_strategy="replan_on_failure",
        )
        new_dag = patch1.apply_to(dag)
        assert new_dag.nodes[1].status == "failed"

        patch2 = DagPlanPatch(
            modified_nodes={"n3": DagNodePatch(node_id="n3", status="adapted")},
            replan_strategy="replan_on_failure",
        )
        merged = patch1.merge_with(patch2)
        assert "n1" in merged.modified_nodes
        assert "n3" in merged.modified_nodes


class TestFederationCircuitV2Selection:
    def test_get_breaker_v2_selected(self, monkeypatch):
        s = Settings()
        s.federation_circuit_v2_enabled = True
        monkeypatch.setattr("agentportcore.engine.config.settings.get_settings", lambda: s)
        breaker = FederationCircuitBreakerV2.get_breaker()
        assert isinstance(breaker, FederationCircuitBreakerV2)


class TestTieredBlackboardIntegrated:
    def test_delta_export(self):
        tb = TieredBlackboard(run_id="test-run")
        tb.put("wave0", "wave_index", 0)
        tb.put("run", "status", "running")
        tb.put("global", "tenant", "test-tenant")
        snap = tb.snapshot()
        assert snap is not None

    def test_cross_tier_visibility(self):
        tb = TieredBlackboard(run_id="test-run")
        tb.put("k1", "v1", tier="wave_private")
        tb.put("k2", "v2", tier="shared")
        r1 = tb.get("k1", scope="wave")
        r2 = tb.get("k2", scope="run")
        assert r1 == "v1", f"expected v1, got {r1}"
        assert r2 == "v2", f"expected v2, got {r2}"


class TestDeltaCheckpointIntegrated:
    @pytest.mark.asyncio
    async def test_save_and_replay(self):
        store = DeltaCheckpointStore()
        dag_plan = DagPlan(
            plan_type="test",
            nodes=[DagNode(node_id=f"n{i}", agent_slug=f"a{i}", description=f"t{i}") for i in range(3)],
            waves=[["n0"], ["n1", "n2"]],
        )
        store.save_baseline("run-1", dag_plan)
        rc1 = RunDelta(
            iteration=1,
            dag_node_status_changes={"n1": NodeStatusChange(node_id="n1", old_status="pending", new_status="running")},
            supervisor_decision="CONTINUE",
        )
        rc2 = RunDelta(
            iteration=2,
            dag_node_status_changes={"n1": NodeStatusChange(node_id="n1", old_status="running", new_status="completed"),
                                     "n2": NodeStatusChange(node_id="n2", old_status="pending", new_status="running")},
            replan_patch_applied=True,
            supervisor_decision="CONTINUE",
        )
        rc3 = RunDelta(
            iteration=3,
            dag_node_status_changes={"n2": NodeStatusChange(node_id="n2", old_status="running", new_status="completed")},
            supervisor_decision="FINISH",
        )
        await store.save_delta("run-1", rc1)
        await store.save_delta("run-1", rc2)
        await store.save_delta("run-1", rc3)

        snap = await store.replay_to("run-1", 2)
        assert snap is not None
        assert snap.supervisor_decision == "CONTINUE"
        assert "n1" in snap.completed_node_ids

        latest = store.latest_checkpoint_iteration("run-1")
        assert latest == 3


class TestSupervisorEntityIntegrated:
    def test_supervisor_state_defaults(self):
        state = PlannerAgentSupervisorState()
        assert isinstance(state, dict)
        assert state.get("iteration", 0) == 0

    def test_wave_step_result(self):
        wr = WaveStepResult(completed=True, wave_index=0, node_results={}, elapsed_ms=100)
        assert wr.completed is True

    def test_batch_replan_request_result(self):
        dag = DagPlan(
            plan_type="test",
            nodes=[DagNode(node_id=f"n{i}", agent_slug=f"a{i}", description=f"t{i}") for i in range(3)],
            waves=[["n0"], ["n1", "n2"]],
        )
        req = BatchReplanRequest(dag_plan=dag, node_failures=["n1", "n2"])
        res = BatchReplanResult(total_nodes_processed=3)
        assert len(req.node_failures) == 2
        assert res.total_nodes_processed == 3


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
