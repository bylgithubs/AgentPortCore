from __future__ import annotations

from agentportcore.engine.domain.dynamic import BuildPlanInput, ComplexityLevel
from agentportcore.engine.domain.dynamic.services.dag_plan_builder import DagPlanBuilder


class TestDagPlanBuilder:
    def test_l1_single_node(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="hello",
                primary_agent="ChatbotAgent",
                complexity_level=ComplexityLevel.L1_SIMPLE,
                sub_agents=[],
            )
        )
        assert len(plan.nodes) == 1
        assert plan.estimated_total_waves >= 1

    def test_l2_two_step(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="search_and_compare",
                primary_agent="ChatbotAgent",
                complexity_level=ComplexityLevel.L2_MODERATE,
                sub_agents=["SearchAgent"],
            )
        )
        assert len(plan.nodes) >= 2

    def test_l3_plan_execute_verify(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="complex_task",
                primary_agent="ChatbotAgent",
                complexity_level=ComplexityLevel.L3_COMPLEX,
                sub_agents=["PlanAgent", "ExecAgent"],
                need_verify=True,
            )
        )
        assert plan.verify_node is not None

    def test_l4_parallel_branches(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="mega_complex",
                primary_agent="ChatbotAgent",
                complexity_level=ComplexityLevel.L4_ADVANCED,
                sub_agents=["AgentA", "AgentB", "AgentC"],
            )
        )
        assert plan.estimated_total_waves >= 2
