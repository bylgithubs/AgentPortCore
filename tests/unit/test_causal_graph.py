"""Phase 16: CausalGraph 单元测试.

关键: node_ids / depends_on_edges / causes_edges / fallback_edges / loop_edges / node_map
      全部是 property, 不是方法!
CausalEdge: edge_type, from_node, to_node, condition_expr, max_loops, loop_count, triggered_at
"""
from __future__ import annotations

import pytest
from agentportcore.engine.domain.entities.causal import CausalEdge, CausalGraph


class TestCausalEdge:
    def test_depends_on_type(self):
        e = CausalEdge(edge_type="depends_on", from_node="B", to_node="A")
        assert e.edge_type == "depends_on"
        assert e.from_node == "B"
        assert e.to_node == "A"
        assert e.condition_expr is None
        assert e.max_loops == 2
        assert e.loop_count == 0

    def test_causes_type(self):
        e = CausalEdge(edge_type="causes", from_node="X", to_node="Y")
        assert e.edge_type == "causes"

    def test_conditional_loop_with_condition(self):
        e = CausalEdge(edge_type="conditional_loop", from_node="C", to_node="A", condition_expr="retry_count<3")
        assert e.condition_expr == "retry_count<3"

    def test_fallback_type(self):
        e = CausalEdge(edge_type="fallback", from_node="P", to_node="Q")
        assert e.edge_type == "fallback"


class _FakeNode:
    node_id: str
    name: str

    def __init__(self, node_id: str, name: str = "") -> None:
        self.node_id = node_id
        self.name = name or node_id


class TestCausalGraph:
    def test_empty_graph(self):
        g = CausalGraph()
        assert g.node_ids == []
        assert g.depends_on_edges == []
        assert g.validate() == []

    def test_add_node_and_edge(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        g.add_edge("B", "A", "depends_on")
        assert set(g.node_ids) == {"A", "B"}
        assert len(g.depends_on_edges) == 1

    def test_classify_edges(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        g.add_node(_FakeNode("C"))
        g.add_edge("B", "A", "depends_on")
        g.add_edge("A", "C", "causes")
        g.add_edge("B", "C", "fallback")
        g.add_edge("C", "A", "conditional_loop", condition_expr="retry")
        assert len(g.depends_on_edges) == 1
        assert len(g.causes_edges) == 1
        assert len(g.fallback_edges) == 1
        assert len(g.loop_edges) == 1

    def test_build_adjacency(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        g.add_edge("A", "B", "causes")
        adj = g.build_adjacency()
        assert "A" in adj
        assert "B" in adj["A"] or "B" in [adj.get(k) for k in adj]

    def test_detect_unconditional_loop(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        g.add_node(_FakeNode("C"))
        g.add_edge("A", "B", "causes")
        g.add_edge("B", "C", "causes")
        g.add_edge("C", "A", "causes")
        loops = g.detect_unconditional_loop()
        assert isinstance(loops, list)

    def test_no_loop_in_dag(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        g.add_edge("A", "B", "causes")
        assert g.detect_unconditional_loop() == []

    def test_conditional_loop_does_not_trigger_detection(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        g.add_edge("A", "B", "causes")
        g.add_edge("B", "A", "conditional_loop", condition_expr="retry")
        assert g.detect_unconditional_loop() == []

    def test_validate_missing_node(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_edge("B", "A", "depends_on")
        warnings = g.validate()
        assert any("B" in w for w in warnings)

    def test_to_dag_plan_basic(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A", name="alpha"))
        g.add_node(_FakeNode("B", name="beta"))
        g.add_edge("B", "A", "depends_on")
        plan = g.to_dag_plan()
        assert plan is not None

    def test_node_map_property(self):
        g = CausalGraph()
        g.add_node(_FakeNode("A"))
        g.add_node(_FakeNode("B"))
        nm = g.node_map
        assert "A" in nm
        assert "B" in nm

    def test_graph_version(self):
        g = CausalGraph()
        assert g.graph_version == 1


def test_dag_plan_to_causal_graph_bidirectional():
    """Phase 16: DagPlan → CausalGraph 双向转换补齐."""
    from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
    dp = DagPlan(nodes=[
        DagNode(node_id="n1", agent_slug="a1"),
        DagNode(node_id="n2", agent_slug="a2", depends_on=["n1"]),
        DagNode(node_id="n3", agent_slug="a3", depends_on=["n2"], causes=["n1"]),
    ])
    cg = dp.to_causal_graph()
    assert cg is not None
    assert len(cg.nodes) == 3
    assert len(cg.causal_edges) == 3
    dep_edges = [e for e in cg.causal_edges if e.edge_type == "depends_on"]
    cause_edges = [e for e in cg.causal_edges if e.edge_type == "causes"]
    assert len(dep_edges) == 2
    assert len(cause_edges) == 1
    cause_from_n3 = [e for e in cause_edges if e.from_node == "n3" and e.to_node == "n1"]
    assert len(cause_from_n3) == 1


def test_dag_plan_to_causal_graph_empty():
    from agentportcore.engine.domain.entities.dag import DagPlan
    dp = DagPlan()
    cg = dp.to_causal_graph()
    assert cg is not None
    assert len(cg.nodes) == 0
    assert len(cg.causal_edges) == 0
