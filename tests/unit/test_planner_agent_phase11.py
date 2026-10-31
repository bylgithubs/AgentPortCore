"""Phase 11: PlannerAgent (SupervisorLoop) 单元测试.

覆盖:
- PlannerAgent 实例化
- PlannerAgentState / PlannerAgentSupervisorState 实体构造
- run_supervisor_loop / run_supervisor_loop_cancellable / plan 签名存在
"""
from __future__ import annotations

import pytest

from agentportcore.engine.domain.dynamic.services.planner_agent import (
    PlannerAgent,
    PlannerAgentState,
    PlannerAgentSupervisorState,
)


class TestPlannerAgentEntities:
    def test_state_minimal_construct(self):
        s = PlannerAgentState(
            query="test query",
            conversation_history=[],
            available_agents=[],
        )
        assert s.query == "test query"
        assert s.complexity_level == "L2"

    def test_supervisor_state_minimal_construct(self):
        ss = PlannerAgentSupervisorState(
            query="test query",
            conversation_history=[],
            available_agents=[],
            execution_results=[],
            failed_nodes=[],
            execution_started_at=0.0,
            ctx={},
        )
        assert ss.iteration == 0
        assert ss.max_iterations == 8


class TestPlannerAgent:
    def test_instantiation(self):
        pa = PlannerAgent()
        assert pa is not None

    def test_run_supervisor_loop_exists(self):
        pa = PlannerAgent()
        assert hasattr(pa, "run_supervisor_loop")
        assert callable(pa.run_supervisor_loop)

    def test_run_supervisor_loop_cancellable_exists(self):
        pa = PlannerAgent()
        assert hasattr(pa, "run_supervisor_loop_cancellable")
        assert callable(pa.run_supervisor_loop_cancellable)

    def test_plan_exists(self):
        pa = PlannerAgent()
        assert hasattr(pa, "plan")
        assert callable(pa.plan)