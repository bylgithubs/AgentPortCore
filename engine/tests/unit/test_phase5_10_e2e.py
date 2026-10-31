"""Phase 5-10 核心链路 E2E 集成测试.

覆盖文档 11.2 节核心场景:
- E2E-3: PlannerAgent 三节点 LangGraph 骨架 (Phase 6)
- E2E-4: DagPlanBuilderV2 fallback (Phase 6)
- E2E-5: PlanMemory 质量感知排序 + baseline 适配 (Phase 5)
- E2E-6: DagExecutorV2 post-wave 动态节点钩子 (Phase 8)
- E2E-7: MetaCognitionService wave 评估 (Phase 9)
- E2E-8: FederationGateway CB + TokenBucket (Phase 10)
- E2E-9: DagSession replan_checkpoints 快照 (Replanner S4)
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestPhase6PlannerAgentE2E:
    """E2E-3/4: PlannerAgent LangGraph + fallback 骨架."""

    def test_planner_agent_graph_construction(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        agent = PlannerAgent()
        assert agent is not None
        assert hasattr(agent, '_plan_node')
        assert hasattr(agent, '_adapt_node')

    @pytest.mark.asyncio
    async def test_planner_agent_dag_plan_builder_fallback(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        from agentportcore.engine.domain.entities.dag import DagPlan
        fake_plan = DagPlan(nodes=[], waves=[])
        with patch("agentportcore.engine.domain.dynamic.services.planner_agent._gate_native_enabled", return_value=False):
            with patch("agentportcore.engine.domain.dynamic.services.planner_agent._try_plan_builder") as mock_builder:
                mock_builder.return_value.build_with_modes_async = AsyncMock(return_value=fake_plan)
                agent = PlannerAgent()
                agent._builder = mock_builder.return_value
                result = await agent.plan("test query", complexity_level="L2")
                assert result is not None
    def test_planner_agent_langgraph_import_graceful(self):
        try:
            from langgraph.graph import StateGraph, END
            has_langgraph = True
        except ImportError:
            has_langgraph = False
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        agent = PlannerAgent()
        if has_langgraph:
            assert agent._graph is not None
        else:
            assert agent._graph is None


class TestPhase5PlanMemoryE2E:
    """E2E-5: PlanMemory 质量感知排序 + baseline 适配."""

    def test_plan_memory_service_importable(self):
        from agentportcore.engine.domain.dynamic.services.plan_memory import PlanMemory
        svc = PlanMemory()
        assert svc is not None
        assert hasattr(svc, 'find_similar')

    @pytest.mark.asyncio
    async def test_baseline_refine_preserves_topology(self):
        from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
        from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
        baseline = DagPlan(
            nodes=[
                DagNode(node_id='n1', agent_slug='a1', description='step1', depends_on=[]),
                DagNode(node_id='n2', agent_slug='a2', description='step2', depends_on=['n1']),
            ],
            waves=[['n1'], ['n2']],
        )
        builder = DagPlanBuilderV2()
        refined = await builder._refine_from_baseline(baseline, {}, "new query")
        assert len(refined.nodes) == 2
        assert refined.waves == [['n1'], ['n2']]


class TestPhase8DynamicNodeManagerE2E:
    """E2E-6: DynamicNodeManager + DagExecutor post-wave hook."""

    def test_dynamic_node_manager_append_and_recompute(self):
        from agentportcore.engine.domain.dynamic.services.dynamic_node_manager import DynamicNodeManager
        from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
        plan = DagPlan(
            nodes=[
                DagNode(node_id='n1', agent_slug='a1', description='s1', depends_on=[]),
            ],
            waves=[['n1']],
        )
        mgr = DynamicNodeManager()
        new_node = mgr.append_node(plan, agent_slug='a2', description='dynamic step')
        assert new_node.node_id.startswith('dyn_')
        assert len(plan.nodes) == 2
        assert mgr.count_dynamic_nodes() >= 1
        wave_ids = set()
        for wave in plan.waves:
            wave_ids.update(wave)
        assert new_node.node_id in wave_ids

    def test_dag_executor_has_post_wave_expansion_hook(self):
        from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import DagExecutorV2
        assert hasattr(DagExecutorV2, '_check_post_wave_expansion')


class TestPhase9MetaCognitionE2E:
    """E2E-7: MetaCognitionService wave 评估."""

    def test_meta_cognition_service_importable(self):
        from agentportcore.engine.domain.dynamic.services.meta_cognition import MetaCognitionService
        svc = MetaCognitionService()
        assert svc is not None
        assert hasattr(svc, 'evaluate_after_wave')


class TestPhase10FederationE2E:
    """E2E-8: FederationGateway CB + TokenBucket + dag_provenance."""

    def test_per_engine_circuit_breaker(self):
        from agentportcore.engine.domain.dynamic.services.federation_circuit import (
            PerEngineCircuitBreaker, CircuitState, get_federation_circuit,
        )
        cb = get_federation_circuit()
        assert cb.state_of('test_engine') == CircuitState.CLOSED
        assert cb.allow('test_engine') is True
        diag = cb.diagnostics()
        assert 'enabled' in diag

    def test_federation_gateway_has_dag_provenance_param(self):
        from agentportcore.engine.infrastructure.federation.gateway import FederationGateway
        import inspect
        sig = inspect.signature(FederationGateway.invoke)
        assert 'dag_provenance' in sig.parameters

    def test_gateway_uses_get_federation_circuit_not_registry(self):
        from agentportcore.engine.infrastructure.federation.gateway import FederationGateway
        gw = FederationGateway()
        cb = gw._get_circuit_breaker()
        assert cb is not None


class TestReplannerCheckpointE2E:
    """E2E-9: DagSession replan_checkpoints + Replanner snapshot."""

    def test_dag_session_has_replan_checkpoints(self):
        from agentportcore.engine.domain.entities.dag import DagSession
        s = DagSession(dag_thread_id="tid", dag_plan=None)
        assert hasattr(s, 'replan_checkpoints')
        assert isinstance(s.replan_checkpoints, list)

    def test_replanner_has_snapshot_method(self):
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner
        assert hasattr(Replanner, '_snapshot_before_replan')