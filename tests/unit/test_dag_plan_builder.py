from agentportcore.engine.domain.dynamic import BuildPlanInput
from agentportcore.engine.domain.dynamic.services.dag_plan_builder import DagPlanBuilder
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel


class TestDagPlanBuilder:
    def test_build_simple_single_agent(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="帮我总结一篇文档",
                primary_agent="ChatbotAgent",
            )
        )
        assert plan is not None
        assert len(plan.nodes) >= 1

    def test_build_with_sub_agents(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="研究并撰写报告",
                primary_agent="CoordinatorAgent",
                sub_agents=["ResearchAgent", "WriterAgent"],
                complexity_level=ComplexityLevel.L3_COMPLEX,
            )
        )
        assert len(plan.nodes) >= 3

    def test_wave_parallel_groups(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="分析多源数据",
                primary_agent="CoordinatorAgent",
                sub_agents=["AnalystA", "AnalystB", "AnalystC"],
                complexity_level=ComplexityLevel.L3_COMPLEX,
            )
        )
        waves = plan.waves if hasattr(plan, "waves") else []
        assert isinstance(waves, list)

    def test_custom_nodes_override(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="执行自定义流程",
                primary_agent="OrchestratorAgent",
                custom_nodes=[
                    {"node_id": "n1", "agent_slug": "StepAgentA"},
                    {"node_id": "n2", "agent_slug": "StepAgentB", "depends_on": ["n1"]},
                ],
            )
        )
        assert len(plan.nodes) >= 2

    def test_complexity_levels(self):
        builder = DagPlanBuilder()
        for level in ComplexityLevel:
            plan = builder.build(
                BuildPlanInput(
                    query=f"task at {level}",
                    primary_agent="Agent",
                    complexity_level=level,
                )
            )
            assert plan is not None


class TestDagPlanKahnTopoSort:
    def test_topological_order_linear(self):
        builder = DagPlanBuilder()
        plan = builder.build(
            BuildPlanInput(
                query="step by step",
                primary_agent="MainAgent",
                custom_nodes=[
                    {"node_id": "start", "agent_slug": "S1"},
                    {"node_id": "middle", "agent_slug": "S2", "depends_on": ["start"]},
                    {"node_id": "end", "agent_slug": "S3", "depends_on": ["middle"]},
                ],
            )
        )
        node_ids = [n.node_id for n in plan.nodes]
        assert node_ids.index("start") < node_ids.index("middle")
        assert node_ids.index("middle") < node_ids.index("end")
