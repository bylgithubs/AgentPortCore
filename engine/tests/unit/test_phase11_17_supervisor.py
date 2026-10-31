"""Phase 11-17 Integration Tests (API-aligned)."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import pytest


class TestSupervisorLoopPlannerAgent:
    async def test_direct_import(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        assert PlannerAgent() is not None

    async def test_has_run_supervisor_loop(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        from inspect import iscoroutinefunction
        agent = PlannerAgent()
        assert hasattr(agent, "run_supervisor_loop")
        assert iscoroutinefunction(agent.run_supervisor_loop)

    async def test_cancellable_method_exists(self):
        from agentportcore.engine.domain.dynamic.services.planner_agent import PlannerAgent
        agent = PlannerAgent()
        assert hasattr(agent, "run_supervisor_loop_cancellable")


class TestBatchReplanner:
    async def test_imports(self):
        from agentportcore.engine.domain.dynamic.services.batch_replanner import BatchReplanner
        from agentportcore.engine.domain.entities.supervisor import NodeFailure
        assert BatchReplanner() is not None

    async def test_node_failure_entity(self):
        from agentportcore.engine.domain.entities.supervisor import NodeFailure
        nf = NodeFailure(node_id="n1", reason="dep_failed", error_message="timeout")
        assert nf.node_id == "n1"


class TestTieredBlackboard:
    def test_put_get(self):
        from agentportcore.engine.domain.dynamic.services.tiered_blackboard import TieredBlackboard
        bb = TieredBlackboard()
        bb.put("k", "v")
        assert bb.get("k") == "v"


class TestFederationCircuitV2:
    async def test_circuit_breaks_on_failures(self):
        from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import FederationCircuitBreakerV2
        cb = FederationCircuitBreakerV2.instance()
        eid = f"test_{int(time.time())}"
        aslug = "agent"
        for _ in range(6):
            await cb.record_failure(eid, aslug, error="timeout")
        state = cb.get_state(eid, aslug)
        assert state == "OPEN"

    async def test_gateway_phase14_methods(self):
        from agentportcore.engine.infrastructure.federation.gateway import gateway
        from inspect import iscoroutinefunction
        assert hasattr(gateway, "invoke_health_probe")
        assert iscoroutinefunction(gateway.invoke_health_probe)
        assert hasattr(gateway, "invoke_snapshot")


class TestDynamicExecutionMode:
    async def test_classify(self):
        from agentportcore.engine.domain.dynamic.services.dynamic_execution_mode import DynamicExecutionModeClassifier
        classifier = DynamicExecutionModeClassifier.instance()

        @dataclass
        class _N:
            node_id: str = "n"
            agent_slug: str = "a"
            execution_mode: str = "COLLABORATIVE"
            depends_on: list = field(default_factory=list)
            priority: int = 50

        d = await classifier.classify(_N())
        assert d.mode in ("COLLABORATIVE", "PARALLEL", "AUTONOMOUS")
        assert 0.0 <= d.confidence <= 1.0


class TestCausalGraph:
    def test_basic_ops(self):
        from agentportcore.engine.domain.entities.causal import CausalGraph
        cg = CausalGraph()
        cg.add_node("A")
        cg.add_node("B")
        cg.add_edge("A", "B", "depends_on")
        assert len(cg.node_ids) == 2
        assert len(cg.causal_edges) == 1

    def test_to_dag_plan(self):
        from agentportcore.engine.domain.entities.causal import CausalGraph
        cg = CausalGraph()
        cg.add_node("A")
        cg.add_node("B")
        cg.add_edge("A", "B", "depends_on")
        dag = cg.to_dag_plan()
        assert dag is not None
        assert len(dag.nodes) == 2

    def test_unconditional_feedback_loop_detected(self):
        from agentportcore.engine.domain.entities.causal import CausalGraph
        cg = CausalGraph()
        cg.add_node("A")
        cg.add_edge("A", "A", "feedback_loop")
        errs = cg.validate()
        assert len(errs) > 0


class TestDeltaCheckpoint:
    def test_memory_store(self):
        from agentportcore.engine.infrastructure.checkpoint.delta_store import DeltaCheckpointStore
        assert DeltaCheckpointStore.instance() is not None

    def test_postgres_store_class_exists(self):
        from agentportcore.engine.infrastructure.checkpoint.delta_store import PostgresDeltaCheckpointStore
        assert PostgresDeltaCheckpointStore.instance() is not None


class TestDagPlanPatchAtomic:
    def test_no_mutation(self):
        from agentportcore.engine.domain.entities.dag import DagPlan, DagNode, DagPlanPatch, DagNodePatch
        orig = DagPlan(nodes=[DagNode(node_id="n1", agent_slug="a1")])
        patch = DagPlanPatch(modified_nodes={"n1": DagNodePatch(node_id="n1", status="failed")})
        patched = patch.apply_to(orig)
        assert orig.node_map["n1"].status == "pending"
        assert patched.node_map["n1"].status == "failed"

    def test_merge_no_mutation(self):
        from agentportcore.engine.domain.entities.dag import DagPlanPatch, DagNodePatch
        p1 = DagPlanPatch(patch_reason="p1", modified_nodes={"n1": DagNodePatch(node_id="n1", status="c")})
        p2 = DagPlanPatch(patch_reason="p2", modified_nodes={"n1": DagNodePatch(node_id="n1", status="f")})
        merged = p1.merge_with(p2, strategy="latest_wins")
        assert merged is not None
        assert p1.patch_reason == "p1"
        assert p2.patch_reason == "p2"


class TestPlannerOutputCausalEdges:
    def test_has_field(self):
        from agentportcore.engine.domain.value_objects.planner import PlannerOutput, PlannerCausalEdge
        out = PlannerOutput(causal_edges=[
            PlannerCausalEdge(from_node_id="A", to_node_id="B", edge_type="depends_on"),
        ])
        assert len(out.causal_edges) == 1
