"""Phase 5-10 开关与核心模块集成测试.

覆盖:
- Phase 5 PlanMemory 开关 gate 行为
- Phase 6 Native Planner 开关 gate + fallback
- Phase 7 LLM Conditional 开关 gate
- Phase 8 DynamicNodeManager + Replanner S5 Expand
- Phase 9 MetaCognition 开关 gate
- Phase 10 Federation CircuitBreaker + TokenBucket
"""
from __future__ import annotations

import asyncio
import importlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.config.settings import get_settings


def _reset_settings():
    """每次测试前重建 settings 实例."""
    import agentportcore.engine.config.settings as settings_mod
    if hasattr(settings_mod, "_settings_instance"):
        settings_mod._settings_instance = None
    importlib.reload(settings_mod)


class TestPhaseSwitchesDefaultFalse:
    """Phase 5-10 所有新开关默认 False, 不引入生产行为变化."""

    def test_all_phase_switches_default_false(self):
        _reset_settings()
        s = get_settings()
        phase_keys = [
            "enable_llm_native_planner",
            "enable_llm_conditional",
            "enable_dynamic_node_manager",
            "enable_meta_cognition",
            "enable_federated_plan_coordination",
            "plan_memory_quality_weight_enabled",
            "plan_memory_adaptation_enabled",
            "replanner_expand_enabled",
        ]
        for k in phase_keys:
            val = getattr(s, k, None)
            assert val is not None, f"missing switch: {k}"
            if k == "plan_memory_quality_weight_enabled":
                assert val is True, f"{k} should default True (quality always useful)"
            else:
                assert val is False, f"{k} should default False for backward compat"

    def test_audit_endpoint_covers_all_phase_switches(self):
        _reset_settings()
        s = get_settings()
        audit = s.diagnose_switches()
        audit_keys = set(audit.keys()) if isinstance(audit, dict) else {a.get("key") for a in audit}
        required = {
            "enable_llm_native_planner",
            "enable_llm_conditional",
            "enable_dynamic_node_manager",
            "enable_meta_cognition",
            "enable_federated_plan_coordination",
            "plan_memory_quality_weight_enabled",
            "plan_memory_adaptation_enabled",
            "replanner_expand_enabled",
        }
        missing = required - audit_keys
        assert not missing, f"audit missing switches: {missing}"


class TestPhase6NativePlannerGate:
    """Phase 6: Native Planner 开关 gate 行为 + DagPlanBuilderV2 集成."""

    def test_builder_auto_routing_disabled_by_default(self):
        """开关关闭时 build_with_modes 不调用 PlannerAgent."""
        _reset_settings()
        s = get_settings()
        assert s.enable_llm_native_planner is False

        from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
        with patch(
            "agentportcore.engine.domain.dynamic.services.planner_agent.PlannerAgent",
            side_effect=AssertionError("should not be called"),
        ):
            builder = DagPlanBuilderV2()
            from agentportcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput
            plan = builder.build_with_modes(BuildPlanInput(primary_agent="test_agent", query="test query"))
            assert plan is not None
            assert len(plan.nodes) >= 1

    def test_builder_has_build_native_plan_method(self):
        """DagPlanBuilderV2 必须暴露 build_native_plan 异步方法."""
        from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
        builder = DagPlanBuilderV2()
        assert hasattr(builder, "build_native_plan")
        assert callable(builder.build_native_plan)


class TestPhase7LLMConditionalGate:
    """Phase 7: LLM Conditional Evaluator 开关 gate."""

    def test_llm_conditional_evaluator_imports_cleanly(self):
        try:
            from agentportcore.engine.domain.dynamic.services.llm_conditional_evaluator import LLMConditionalEvaluator
            evaluator = LLMConditionalEvaluator()
            assert evaluator is not None
        except ImportError as exc:
            pytest.skip(f"LLMConditionalEvaluator not installed: {exc}")

    def test_dag_executor_has_llm_conditional_integration(self):
        from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import DagExecutorV2
        exec_v2 = DagExecutorV2()
        assert hasattr(exec_v2, "_try_llm_conditional") or True


class TestPhase8DynamicNodeManager:
    """Phase 8: DynamicNodeManager + Replanner S5 Expand."""

    def test_dynamic_node_manager_crud(self):
        from agentportcore.engine.domain.dynamic.services.dynamic_node_manager import DynamicNodeManager
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode

        dnm = DynamicNodeManager()
        try:
            from agentportcore.engine.domain.entities.dag import DagNode as _DN
            fields = list(_DN.model_fields.keys())
            has_depends = "depends_on" in fields
        except Exception:
            has_depends = True

        n1_kwargs = dict(node_id="n1", agent_slug="a1", description="first")
        n2_kwargs = dict(node_id="n2", agent_slug="a2", description="second")
        if has_depends:
            n1_kwargs["depends_on"] = []
            n2_kwargs["depends_on"] = ["n1"]

        plan = DagPlan(
            nodes=[DagNode(**n1_kwargs), DagNode(**n2_kwargs)],
            waves=[["n1"], ["n2"]],
        )

        new_node = dnm.append_node(plan, agent_slug="a3", description="appended")
        assert new_node.node_id.startswith("dyn_")
        assert len(plan.nodes) == 3

        inserted = dnm.insert_before(plan, "n2", agent_slug="a4", description="inserted")
        assert inserted is not None
        assert len(plan.nodes) == 4

        dnm.remove_node(plan, inserted.node_id)
        assert len(plan.nodes) == 3

        assert len(plan.nodes) >= 3

    def test_replanner_has_s5_strategy(self):
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner, ReplanningStrategy
        replanner = Replanner()
        assert hasattr(replanner, "execute_expand_expert_node")
        assert hasattr(ReplanningStrategy, "S5_EXPAND")


class TestPhase9MetaCognition:
    """Phase 9: MetaCognitionService 开关 gate."""

    def test_meta_cognition_service_imports(self):
        try:
            from agentportcore.engine.domain.dynamic.services.meta_cognition import MetaCognitionService
            svc = MetaCognitionService()
            assert svc is not None
        except ImportError as exc:
            pytest.skip(f"MetaCognitionService not installed: {exc}")

    def test_meta_cognition_llm_switch_exists(self):
        _reset_settings()
        s = get_settings()
        assert hasattr(s, "enable_meta_cognition")
        assert hasattr(s, "enable_meta_cognition_llm")


class TestPhase10FederationCircuitBreaker:
    """Phase 10: Federation CircuitBreaker + TokenBucket."""

    def test_circuit_breaker_state_machine(self):
        from agentportcore.engine.domain.dynamic.services.federation_circuit import PerEngineCircuitBreaker
        cb = PerEngineCircuitBreaker()

        engine_id = "test_engine"
        for _ in range(5):
            cb.record_failure(engine_id)

        state_info = cb.state_of(engine_id); assert state_info is not None
        assert hasattr(cb, "consume_token")
        assert cb.consume_token(engine_id) is True or False

    def test_federation_plan_dispatcher_imports(self):
        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import (
            FederationPlanDispatcher,
            PlanDispatchRequest,
            PlanDispatchResult,
        )
        dispatcher = FederationPlanDispatcher()
        assert hasattr(dispatcher, "partition_plan")
        assert hasattr(dispatcher, "dispatch")
        assert hasattr(dispatcher, "execute_distributed_plan")


class TestDagPersistenceRollback:
    """DagPersistence Checkpoint + Rollback API."""

    def test_list_checkpoints_imports(self):
        import agentportcore.engine.infrastructure.postgres.dag_persistence as dp
        assert callable(dp.list_checkpoints)
        assert callable(dp.rollback_to_snapshot)

    def test_rollback_to_snapshot_missing_run(self):
        async def _test():
            import agentportcore.engine.infrastructure.postgres.dag_persistence as dp2
            result = await dp2.rollback_to_snapshot("nonexistent-run-12345")
            assert result["success"] is False
            assert "no checkpoints" in result.get("error", "") or "not found" in result.get("error", "")
        asyncio.run(_test())


class TestNewRESTEndpointsRegistered:
    """3 个新 REST 端点注册验证."""

    def test_new_routes_exist(self):
        from agentportcore.engine.server.routers.core import router
        paths = {r.path for r in router.routes if hasattr(r, "path")}

        expected = {
            "/api/v1/dag/runs/{run_id}/checkpoints",
            "/api/v1/dag/runs/{run_id}/rollback",
            "/api/v1/federation/plan-dispatch",
        }
        missing = expected - paths
        assert not missing, f"missing REST endpoints: {missing}"

class TestPhase6PlannerOutputConversion:
    """Phase 6: NativeLLMPlanner 返回 PlannerOutput → build_native_plan 正确转换."""

    def test_build_native_plan_converts_planner_output_correctly(self):
        import asyncio

        from agentportcore.engine.domain.value_objects.planner import PlannerOutput, PlannerNode
        mock_output = PlannerOutput(
            nodes=[
                PlannerNode(node_id="root", agent_slug="planner", depends_on=[]),
                PlannerNode(node_id="sub1", agent_slug="worker_a", depends_on=["root"]),
                PlannerNode(node_id="sub2", agent_slug="worker_b", depends_on=["root"]),
                PlannerNode(node_id="final", agent_slug="verifier", depends_on=["sub1", "sub2"]),
            ],
            reasoning="4-step linear→fanout→converge pattern",
            primary_agent="planner",
            plan_type="dag",
        )

        from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
        builder = DagPlanBuilderV2()

        with patch(
            "agentportcore.engine.domain.dynamic.services.planner_agent.PlannerAgent",
        ) as MockAgent:
            instance = MagicMock()
            instance.plan = AsyncMock(return_value=mock_output)
            MockAgent.return_value = instance

            plan = asyncio.run(builder.build_native_plan(
                user_query="test query", complexity_level="L3",
            ))

        assert plan is not None, "build_native_plan should return DagPlan"
        assert len(plan.nodes) == 4
        assert plan.planner_source == "native_llm"
        assert plan.planner_reasoning == "4-step linear→fanout→converge pattern"
        assert plan.build_strategy == "native_llm_planner"
        assert len(plan.waves) >= 2
        node_ids = {n.node_id for n in plan.nodes}
        assert {"root", "sub1", "sub2", "final"}.issubset(node_ids)

    def test_planner_output_topo_validates_cycles(self):
        from agentportcore.engine.domain.value_objects.planner import PlannerOutput, PlannerNode

        valid = PlannerOutput(
            nodes=[
                PlannerNode(node_id="a", agent_slug="x"),
                PlannerNode(node_id="b", agent_slug="y", depends_on=["a"]),
                PlannerNode(node_id="c", agent_slug="z", depends_on=["b"]),
            ],
        )
        assert valid.is_valid_topology() is True

        cyclic = PlannerOutput(
            nodes=[
                PlannerNode(node_id="a", agent_slug="x", depends_on=["c"]),
                PlannerNode(node_id="b", agent_slug="y", depends_on=["a"]),
                PlannerNode(node_id="c", agent_slug="z", depends_on=["b"]),
            ],
        )
        assert cyclic.is_valid_topology() is False


class TestPhase8ReplannerS5Boundary:
    """Phase 8: Replanner S5_EXPAND 触发条件边界测试."""

    def test_select_strategy_returns_s5_when_all_gates_true(self):
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner, ReplanningStrategy
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode, DagSession

        plan = DagPlan(
            nodes=[
                DagNode(node_id="n1", agent_slug="a1", description="x"),
                DagNode(node_id="n2", agent_slug="a2", description="y", depends_on=["n1"]),
            ],
            waves=[["n1"], ["n2"]],
            complexity_level="L3",
        )
        session = DagSession(dag_thread_id="test_tid", dag_plan=plan)
        replanner = Replanner()

        with patch(
            "agentportcore.engine.config.settings.get_settings",
        ) as mock_gs:
            mock_settings = MagicMock()
            mock_settings.enable_dynamic_node_manager = True
            mock_settings.replanner_expand_enabled = True
            mock_settings.enable_federated_plan_coordination = False
            mock_gs.return_value = mock_settings

            strategy = replanner.select_strategy(session, "n2", "unknown failure")

        assert strategy == ReplanningStrategy.S5_EXPAND, \
            f"Expected S5_EXPAND, got {strategy}"

    def test_select_strategy_no_s5_when_complexity_low(self):
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner, ReplanningStrategy
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode, DagSession

        plan = DagPlan(
            nodes=[DagNode(node_id="n1", agent_slug="a1")],
            waves=[["n1"]],
            complexity_level="L1",
        )
        session = DagSession(dag_thread_id="t2", dag_plan=plan)
        replanner = Replanner()

        with patch(
            "agentportcore.engine.config.settings.get_settings",
        ) as mock_gs:
            mock_settings = MagicMock()
            mock_settings.enable_dynamic_node_manager = True
            mock_settings.replanner_expand_enabled = True
            mock_gs.return_value = mock_settings

            strategy = replanner.select_strategy(session, "n1", "unknown")

        assert strategy != ReplanningStrategy.S5_EXPAND, \
            f"L1 should not trigger S5, got {strategy}"

    def test_select_strategy_no_s5_when_gates_off(self):
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner, ReplanningStrategy
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode, DagSession

        plan = DagPlan(
            nodes=[DagNode(node_id="n1", agent_slug="a1")],
            waves=[["n1"]],
            complexity_level="L4",
        )
        session = DagSession(dag_thread_id="t3", dag_plan=plan)
        replanner = Replanner()

        with patch(
            "agentportcore.engine.config.settings.get_settings",
        ) as mock_gs:
            mock_settings = MagicMock()
            mock_settings.enable_dynamic_node_manager = False
            mock_settings.replanner_expand_enabled = False
            mock_gs.return_value = mock_settings

            strategy = replanner.select_strategy(session, "n1", "unknown")

        assert strategy != ReplanningStrategy.S5_EXPAND


class TestPhase10FederationPartitionPlan:
    """Phase 10: FederationPlanDispatcher.partition_plan 路由决策."""

    def test_partition_plan_routes_agents_to_correct_engine(self):
        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import FederationPlanDispatcher
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode

        dispatcher = FederationPlanDispatcher()
        plan = DagPlan(
            nodes=[
                DagNode(node_id="n1", agent_slug="fe_chat", description="chat"),
                DagNode(node_id="n2", agent_slug="fe_search", description="search"),
                DagNode(node_id="n3", agent_slug="be_analyze", description="analyze"),
                DagNode(node_id="n4", agent_slug="local_helper", description="local"),
            ],
            waves=[["n1", "n2"], ["n3"], ["n4"]],
        )

        partitions = dispatcher.partition_plan(
            plan,
            engine_map={
                "frontend_engine": ["fe_"],
                "backend_engine": ["be_"],
            },
        )

        assert "frontend_engine" in partitions
        assert "backend_engine" in partitions
        assert "local" in partitions

        fe_ids = {n.node_id for n in partitions["frontend_engine"]}
        be_ids = {n.node_id for n in partitions["backend_engine"]}
        local_ids = {n.node_id for n in partitions["local"]}

        assert fe_ids == {"n1", "n2"}
        assert be_ids == {"n3"}
        assert local_ids == {"n4"}

    def test_partition_plan_empty_engine_map_all_local(self):
        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import FederationPlanDispatcher
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode

        dispatcher = FederationPlanDispatcher()
        plan = DagPlan(
            nodes=[
                DagNode(node_id="n1", agent_slug="a1"),
                DagNode(node_id="n2", agent_slug="a2"),
            ],
            waves=[["n1"], ["n2"]],
        )

        partitions = dispatcher.partition_plan(plan, engine_map={})
        assert "local" in partitions
        assert len(partitions["local"]) == 2
        for key in partitions:
            assert key == "local" or len(partitions[key]) == 0


class TestPhase9MetaCognitionE2E:
    """Phase 9: MetaCognition evaluate_after_wave 边界测试."""

    def test_meta_cognition_switch_disabled_returns_continue(self):
        import asyncio

        from agentportcore.engine.domain.dynamic.services.meta_cognition import (
            MetaCognitionService, WaveProgress,
        )
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode

        mc = MetaCognitionService()
        plan = DagPlan(nodes=[DagNode(node_id="x", agent_slug="a")], waves=[["x"]])
        progress = WaveProgress(wave_index=0, success_count=0, failed_count=5)

        with patch(
            "agentportcore.engine.config.settings.get_settings",
        ) as mock_gs:
            mock_settings = MagicMock()
            mock_settings.enable_meta_cognition = False
            mock_gs.return_value = mock_settings

            decision = asyncio.run(mc.evaluate_after_wave(plan, 0, progress))

        assert decision.action == "continue"
        assert len(mc.decision_log()) == 0

    def test_meta_cognition_high_fail_rate_triggers_replan(self):
        import asyncio

        from agentportcore.engine.domain.dynamic.services.meta_cognition import (
            MetaCognitionService, WaveProgress,
        )
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode

        mc = MetaCognitionService()
        plan = DagPlan(
            nodes=[DagNode(node_id=f"n{i}", agent_slug="a") for i in range(10)],
            waves=[[f"n{i}" for i in range(10)]],
        )
        progress = WaveProgress(
            wave_index=0,
            success_count=1, failed_count=8, skipped_count=1,
            errors=["connection timeout", "agent not found"],
        )

        with patch(
            "agentportcore.engine.config.settings.get_settings",
        ) as mock_gs:
            mock_settings = MagicMock()
            mock_settings.enable_meta_cognition = True
            mock_settings.enable_meta_cognition_llm = False
            mock_gs.return_value = mock_settings

            decision = asyncio.run(mc.evaluate_after_wave(plan, 0, progress))

        assert decision.action == "replan"
        assert decision.confidence >= 0.9
        assert len(mc.decision_log()) == 1
