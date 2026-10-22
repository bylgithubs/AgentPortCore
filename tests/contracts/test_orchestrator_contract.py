"""Orchestrator 层行为契约验证测试

覆盖六大协作单元的行为契约：
  ① DagPlanBuilder 构建契约
  ② DynamicPortBundle.planning LangGraph Wave 并行契约
  ③ Replanner 重规划契约（async）
  ④ FederationRouter 路由契约
  ⑤ DynamicPortBundle.collaboration 联邦路由契约
  ⑥ (删除) DagExecutor / CollaborationEngine 已废弃 — 改用 DynamicPortBundle
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from agentportcore.contracts.collaboration import CollaborationPort
from agentportcore.engine.domain.dynamic import get_dynamic_bundle
from agentportcore.engine.domain.dynamic.services.dag_plan_builder import (
    BuildPlanInput,
    ComplexityLevel,
    DagNode,
    DagPlan,
    DagPlanBuilder,
)
from agentportcore.engine.domain.dynamic.services.federation_router import (
    EngineEndpoint,
    FederationRouter,
)
from agentportcore.engine.domain.dynamic.services.replanner import DagSession, Replanner


def _make_session(*nodes_spec: tuple[str, str, list[str]]) -> DagSession:
    nodes = [
        DagNode(node_id=nid, agent_slug=slug, description=f"desc-{nid}", depends_on=deps)
        for nid, slug, deps in nodes_spec
    ]
    plan = DagPlan(nodes=nodes, waves=[], plan_type="dag", complexity_level="L2")
    return DagSession(dag_thread_id="t-" + nodes[0].node_id, dag_plan=plan)


class TestDagPlanBuilderContract:
    def test_l1_single_node(self) -> None:
        builder = DagPlanBuilder()
        inp = BuildPlanInput(query="greeting", primary_agent="chatbot", complexity_level=ComplexityLevel.L1_SIMPLE)
        plan = builder.build(inp)
        assert plan.node_count == 1
        assert plan.complexity_level == "L1"

    def test_custom_nodes_take_precedence(self) -> None:
        builder = DagPlanBuilder()
        custom = [
            {"node_id": "a", "agent_slug": "r1", "description": "research", "depends_on": []},
            {"node_id": "b", "agent_slug": "r2", "description": "write", "depends_on": ["a"]},
        ]
        inp = BuildPlanInput(query="article", primary_agent="writer", custom_nodes=custom)
        plan = builder.build(inp)
        assert plan.node_count == 2
        node_ids = {n.node_id for n in plan.nodes}
        assert node_ids == {"a", "b"}
        node_a = next(n for n in plan.nodes if n.node_id == "a")
        assert node_a.depends_on == []
        node_b = next(n for n in plan.nodes if n.node_id == "b")
        assert node_b.depends_on == ["a"]

    def test_l3_complexity_more_nodes(self) -> None:
        builder = DagPlanBuilder()
        inp_simple = BuildPlanInput(query="q", primary_agent="a", complexity_level=ComplexityLevel.L2_MODERATE)
        inp_complex = BuildPlanInput(
            query="q", primary_agent="a", sub_agents=["b", "c", "d"], complexity_level=ComplexityLevel.L3_COMPLEX
        )
        plan_s = builder.build(inp_simple)
        plan_c = builder.build(inp_complex)
        assert plan_c.node_count > plan_s.node_count


class TestDynamicPlanningPortContract:
    @pytest.mark.asyncio
    async def test_langgraph_wave_parallel_structure(self) -> None:
        bundle = get_dynamic_bundle()
        agents = [
            {"slug": "r1", "capabilities": ["research"]},
            {"slug": "r2", "capabilities": ["write"]},
            {"slug": "w1", "capabilities": ["verify"]},
        ]
        plan = await bundle.planning.build_graph("write an article", agents)
        assert plan is not None
        waves = getattr(plan, "waves", None) or getattr(plan, "_waves", [])
        assert len(waves) >= 1


class TestReplannerContract:
    @pytest.mark.asyncio
    async def test_returns_alternative_plan(self) -> None:
        session = _make_session(("A", "r1", []), ("B", "r2", ["A"]), ("C", "w1", ["B"]))
        rp = Replanner(max_replans=3)
        alt = await rp.replan_on_failure(session, failed_node_id="B", reason="timeout")
        assert alt is not None
        assert isinstance(alt, DagPlan)

    @pytest.mark.asyncio
    async def test_returns_none_after_max_replans(self) -> None:
        session = _make_session(("A", "r1", []), ("B", "w1", ["A"]))
        rp = Replanner(max_replans=1)
        await rp.replan_on_failure(session, "A", "err1")
        alt = await rp.replan_on_failure(session, "A", "err2")
        assert alt is None

    @pytest.mark.asyncio
    async def test_counter_isolated_per_session(self) -> None:
        plan = DagPlan(
            nodes=[DagNode(node_id="x", agent_slug="a", description="d", depends_on=[])],
            waves=[],
            complexity_level="L2",
        )
        s1 = DagSession(dag_thread_id="iso-1", dag_plan=plan)
        s2 = DagSession(dag_thread_id="iso-2", dag_plan=plan)
        rp = Replanner(max_replans=1)
        assert await rp.replan_on_failure(s1, "x", "e") is not None
        assert await rp.replan_on_failure(s1, "x", "e") is None
        assert await rp.replan_on_failure(s2, "x", "e") is not None


class TestFederationRouterContract:
    def test_route_node_picks_least_concurrent_healthy(self) -> None:
        router = FederationRouter()
        router.register(EngineEndpoint(engine_id="e1", base_url="http://e1", concurrency=5))
        router.register(EngineEndpoint(engine_id="e2", base_url="http://e2", concurrency=0))
        chosen = router.route_node("n1", "agent-a")
        assert chosen is not None
        assert chosen.engine_id == "e2"

    def test_route_returns_none_when_no_healthy(self) -> None:
        router = FederationRouter()
        router.register(EngineEndpoint(engine_id="e1", base_url="http://e1", healthy=False))
        assert router.route_node("n1", "a") is None

    def test_release_decrements_concurrency(self) -> None:
        router = FederationRouter()
        router.register(EngineEndpoint(engine_id="e1", base_url="http://e1", concurrency=3))
        router.release("e1")
        assert router._endpoints["e1"].concurrency == 2

    def test_unhealthy_not_routed(self) -> None:
        router = FederationRouter()
        router.register(EngineEndpoint(engine_id="e1", base_url="http://e1", healthy=True))
        router.mark_unhealthy("e1")
        assert router.route_node("n1", "a") is None
        router.mark_healthy("e1")
        assert router.route_node("n1", "a") is not None


class TestDynamicCollaborationPortContract:
    @pytest.mark.asyncio
    async def test_bundle_collaboration_port_accessible(self) -> None:
        bundle = get_dynamic_bundle()
        assert bundle.collaboration is not None
        assert hasattr(bundle.collaboration, "route_federation")
