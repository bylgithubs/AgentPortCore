"""Phase 18-24 Core Unit Tests

覆盖:
  Phase 18 SelfReflection (MetaCognition + QualitativeReflector)
  Phase 19 PlanCompiler (四校验 + 三优化)
  Phase 20 AgentManifest V2 (CapabilitySpec + PricingTier + V1 fallback)
  Phase 21 CapabilityAwareReplanner + DirectHandoff
  Phase 22 PlanTree
  Phase 23 DagChaosRunner + CostBudgetAllocator + PlanRegressionTest
  Phase 24 ProtocolAligner + BenchmarkHarness

注意: 阶段 A (双态编排迁移) 后生产目标 enable_* 开关默认 True (全能力激活); 需禁用某能力的测试应显式置 False.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))


# ── Phase 20: AgentManifest V2 ──────────────────────────────────

def test_phase20_manifest_v2_capability_specs():
    from agentportcore.engine.domain.entities.agent import AgentManifest

    m = AgentManifest(
        slug="test-agent",
        name="Test Agent",
        capability_specs=[],
    )
    assert m.slug == "test-agent"
    assert m.get_capability_keys() == set()


def test_phase20_manifest_v2_pricing_tier():
    from agentportcore.engine.domain.entities.agent import AgentManifest

    m = AgentManifest(slug="test", name="Test")
    tier = m.effective_pricing_tier()
    assert tier is not None
    assert tier.tier == "low"


def test_phase20_manifest_v2_matches_capability_fallback():
    from agentportcore.engine.domain.entities.agent import AgentManifest
    from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability

    m = AgentManifest(
        slug="test",
        name="Test",
        capabilities=[AgentCapability.CODE_GENERATION],
    )
    assert m.matches_capability("code_generation")
    assert m.matches_capability("CODE_GENERATION")
    assert not m.matches_capability("nonexistent_xyz")


# ── Phase 19: PlanCompiler ──────────────────────────────────────

@pytest.mark.asyncio
async def test_phase19_plan_compiler_instantiation():
    from agentportcore.engine.domain.dynamic.services.plan_compiler import (
        PlanCompiler, PlanValidationReport, CompiledPlan,
    )
    pc = PlanCompiler()
    assert pc is not None
    assert hasattr(pc, "compile")


# ── Phase 18: SelfReflection ────────────────────────────────────

@pytest.mark.asyncio
async def test_phase18_self_reflection_meta_cognition_skip():
    from agentportcore.engine.domain.dynamic.services.self_reflection import SelfReflectionService

    svc = SelfReflectionService()
    with patch.object(SelfReflectionService, "_get_settings") as mock_s:
        mock_s.return_value = MagicMock(
            enable_reflection_loop=True,
            reflection_trigger_threshold=0.5,
            reflection_confidence_for_override=0.7,
        )
        result = await svc.reflect(
            query="test",
            iteration=0,
            meta_cog_score=0.9,
            wave_index=0,
            completed_nodes=["a", "b"],
            failed_nodes=[],
        )
    assert result is not None
    assert result.source == "meta_cognition"
    assert result.suggested_action == "CONTINUE"


@pytest.mark.asyncio
async def test_phase18_self_reflection_disabled_returns_none():
    from agentportcore.engine.domain.dynamic.services.self_reflection import SelfReflectionService

    svc = SelfReflectionService()
    with patch.object(SelfReflectionService, "_get_settings") as mock_s:
        mock_s.return_value = MagicMock(
            enable_reflection_loop=False,
            reflection_trigger_threshold=0.5,
            reflection_confidence_for_override=0.7,
        )
        result = await svc.reflect(query="test")
        assert result is None


# ── Phase 21: CapabilityAwareReplanner ──────────────────────────

def test_phase21_capability_aware_replanner_instantiation():
    from agentportcore.engine.domain.dynamic.services.capability_aware_replanner import (
        CapabilityAwareReplanner, DirectHandoffRouter,
    )
    r = CapabilityAwareReplanner()
    assert r is not None
    h = DirectHandoffRouter()
    assert h is not None


# ── Phase 22: PlanTree ──────────────────────────────────────────

def test_phase22_plan_tree_node_construction():
    from agentportcore.engine.domain.entities.plan_tree import PlanTreeNode, PlanTree

    node = PlanTreeNode(node_id="n1", node_type="dag_node")
    assert node.node_id == "n1"
    assert node.node_type == "dag_node"
    tree = PlanTree()
    assert tree is not None


# ── Phase 23: Production Hardening ─────────────────────────────

def test_phase23_dag_chaos_runner_should_fail_node():
    from agentportcore.engine.domain.dynamic.services.chaos_and_cost import (
        DagChaosRunner, FaultScenario,
    )
    runner = DagChaosRunner()
    runner.add_fault(FaultScenario(
        fault_type="agent_unavailable",
        target_node_id="node_a",
        fail_rate=1.0,
        injected_at_iteration=1,
    ))
    assert runner.should_fail_node("node_a", iteration=1) is True
    assert runner.should_fail_node("node_a", iteration=0) is False
    assert runner.should_fail_node("node_b", iteration=1) is False


def test_phase23_dag_chaos_runner_get_delay():
    from agentportcore.engine.domain.dynamic.services.chaos_and_cost import (
        DagChaosRunner, FaultScenario,
    )
    runner = DagChaosRunner()
    runner.add_fault(FaultScenario(
        fault_type="timeout",
        target_node_id="node_slow",
        delay_ms=5000,
        injected_at_iteration=2,
    ))
    assert runner.get_delay("node_slow", iteration=3) == 5000
    assert runner.get_delay("node_slow", iteration=1) == 0
    assert runner.get_delay("node_other", iteration=5) == 0


def test_phase23_cost_budget_allocator_instantiation():
    from agentportcore.engine.domain.dynamic.services.chaos_and_cost import CostBudgetAllocator
    alloc = CostBudgetAllocator(total_budget_tokens=10000)
    assert alloc.total_budget_tokens == 10000


def test_phase23_plan_regression_baseline_register():
    from agentportcore.engine.domain.dynamic.services.chaos_and_cost import PlanRegressionTest
    tester = PlanRegressionTest()
    fake_plan = MagicMock()
    fake_plan.nodes = []
    fake_plan.waves = []
    tester.register_baseline("run-001", fake_plan)
    result = tester.get_baseline("run-001")
    assert result is not None
    assert result[0] is fake_plan


# ── Phase 24: Protocol + Benchmark ─────────────────────────────

def test_phase24_protocol_aligner_instantiation():
    from agentportcore.engine.protocol.protocol_aligner import ProtocolAligner
    aligner = ProtocolAligner()
    assert aligner is not None


def test_phase24_benchmark_harness_instantiation():
    from agentportcore.engine.domain.dynamic.services.benchmark_harness import PlanBenchmarkHarness
    h = PlanBenchmarkHarness()
    assert h is not None


# ── All Settings Switches Present ──────────────────────────────

def test_phase18_24_settings_switches_present():
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    required = [
        "enable_reflection_loop",
        "reflection_confidence_for_override",
        "enable_plan_compiler",
        "plan_compiler_strict_mode",
        "enable_manifest_v2_validation",
        "enable_capability_aware_replanner",
        "enable_direct_handoff",
        "enable_plan_tree",
        "enable_dag_chaos",
        "enable_cost_budget_allocator",
        "enable_plan_regression_test",
        "enable_protocol_aligner",
        "enable_benchmark_harness",
    ]
    for name in required:
        assert hasattr(s, name), f"Settings missing: {name}"


def test_phase18_24_settings_defaults_post_phase_a():
    """阶段 A (双态编排迁移) 后默认值约束: 8 个生产目标开关默认 True (全能力激活), 2 个研发/CI 开关保持 False."""
    from agentportcore.engine.config.settings import get_settings
    s = get_settings()
    production_on = [
        "enable_reflection_loop",
        "enable_plan_compiler",
        "enable_manifest_v2_validation",
        "enable_capability_aware_replanner",
        "enable_direct_handoff",
        "enable_plan_tree",
        "enable_cost_budget_allocator",
        "enable_plan_regression_test",
    ]
    for name in production_on:
        val = getattr(s, name)
        assert val is True, f"{name} default should be True (Phase A flip), got {val}"
    dev_off = [
        "enable_dag_chaos",
        "enable_benchmark_harness",
    ]
    for name in dev_off:
        val = getattr(s, name)
        assert val is False, f"{name} default should be False (dev/CI only), got {val}"