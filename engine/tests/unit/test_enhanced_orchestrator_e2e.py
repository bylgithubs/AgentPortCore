"""EnhancedOrchestrator E2E: L1-L4 复杂度端到端流程验证."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.orchestrator.enhanced_orchestrator import _route_after_analyze
from agentportcore.engine.orchestrator.unified_orchestrator import OrchestratorState


class TestComplexityRoutingL1ToL4:
    """L1-L4 复杂度路由验证 — 验证 enhanced_orchestrator 主流程路由正确性."""

    def test_l1_routes_to_direct_run(self):
        state: OrchestratorState = {"complexity_level": "L1", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "direct_run"

    def test_l2_routes_to_plan_memory(self):
        state: OrchestratorState = {"complexity_level": "L2", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan_memory"

    def test_l3_routes_to_plan_memory(self):
        state: OrchestratorState = {"complexity_level": "L3", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan_memory"

    def test_l4_routes_to_plan_memory(self):
        state: OrchestratorState = {"complexity_level": "L4", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan_memory"

    def test_too_vague_routes_to_end(self):
        state: OrchestratorState = {"complexity_level": "L2", "clarity_level": "too_vague"}
        assert _route_after_analyze(state) == "__end__"

    def test_deep_search_routes_to_deep_dispatch(self):
        state: OrchestratorState = {
            "complexity_level": "L4",
            "clarity_level": "clear",
            "needs_deep_search": True,
        }
        assert _route_after_analyze(state) == "deep_dispatch"


class TestEnhancedOrchestratorE2EL1:
    """L1 复杂度: 单Agent直接回答, 不经过 Planner/SecurityGate."""

    @pytest.mark.asyncio
    async def test_l1_route_skips_planner(self):
        state: OrchestratorState = {"complexity_level": "L1", "clarity_level": "clear"}
        route = _route_after_analyze(state)
        assert route == "direct_run"

    @pytest.mark.asyncio
    async def test_l1_direct_run_with_mock_agent(self):
        mock_agent_graph = MagicMock()
        mock_agent_graph.ainvoke = AsyncMock(return_value={"messages": [MagicMock(content="直接回答")]})

        with patch("agentportcore.engine.orchestrator.unified_orchestrator._get_agent_factory") as mock_af:
            mock_factory = MagicMock()
            mock_factory.create = AsyncMock(return_value=mock_agent_graph)
            mock_af.return_value = mock_factory

            from agentportcore.engine.orchestrator.unified_orchestrator import direct_run_node

            state: OrchestratorState = {
                "query": "你好",
                "complexity_level": "L1",
                "conversation_history": [],
            }
            result = await direct_run_node(state)
            update = result.update if hasattr(result, "update") else result
            assert update.get("execution_mode") == "L1_direct_run_v20"


class TestEnhancedOrchestratorE2EL3:
    """L3 复杂度: 经过 Planner → SecurityGate → Execute → Validate."""

    @pytest.mark.asyncio
    async def test_l3_full_plan_path(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "分析数据", "depends_on": []},
                {"task_id": "t2", "agent_slug": "primary", "description": "生成报告", "depends_on": ["t1"]},
            ],
            "synthesis_task_id": "t2",
        }

        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []

        state = {
            "plan": plan,
            "query": "分析数据并生成报告",
            "complexity_level": "L3",
            "iteration": 0,
            "max_iterations": 5,
        }
        passed, reasons = quality_gate_check(state)
        assert isinstance(passed, bool)
        assert isinstance(reasons, list)


class TestEnhancedOrchestratorSecurityGate:
    """SecurityGate 高危任务拦截验证."""

    @pytest.mark.asyncio
    async def test_security_gate_blocks_dangerous_task(self):
        from agentportcore.engine.orchestrator.security_gate import high_risk_detect_node, SecurityGateState

        state: SecurityGateState = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "description": "delete database table users"},
                    {"task_id": "t2", "description": "generate summary"},
                ]
            }
        }
        result = await high_risk_detect_node(state)
        assert "t1" in result["high_risk_tasks"]
        assert "t2" not in result["high_risk_tasks"]


class TestQualityGate:
    """质量门禁验证."""

    def test_quality_gate_empty_plan_fails(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {"plan": {"tasks": []}, "query": "test", "iteration": 0}
        passed, reasons = quality_gate_check(state)
        assert passed is False

    def test_quality_gate_valid_plan_passes(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "agent_slug": "a", "description": "task1", "depends_on": []},
                ],
                "synthesis_task_id": "t1",
            },
            "query": "test query",
            "iteration": 0,
            "task_results": {"t1": "done"},
        }
        passed, reasons = quality_gate_check(state)
        assert passed is True


class TestResourceConflicts:
    """资源冲突检测验证."""

    def test_no_conflicts(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "depends_on": []},
                {"task_id": "t2", "agent_slug": "b", "depends_on": ["t1"]},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []

    def test_write_write_conflict(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "depends_on": [], "description": "update table users set name"},
                {"task_id": "t2", "agent_slug": "b", "depends_on": [], "description": "delete from table users"},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert len(conflicts) > 0


class TestPreflightDAG:
    """Preflight DAG 验证."""

    def test_preflight_valid_dag(self):
        from agentportcore.engine.planning.preflight import preflight_dag_validate

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "depends_on": []},
                {"task_id": "t2", "agent_slug": "b", "depends_on": ["t1"]},
            ],
            "synthesis_task_id": "t2",
        }
        result = preflight_dag_validate(plan)
        assert result.get("valid") is True