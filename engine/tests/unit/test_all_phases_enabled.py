from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.config.settings import Settings
from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import (
    DagPlanBuilderV2,
    ExecutionModeAssigner,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.value_objects.agent_capability import AgentCapability


def _make_plan(n: int = 3) -> DagPlan:
    nodes = [
        DagNode(
            node_id=f"n{i}",
            agent_slug=f"agent-{chr(97 + (i % 3))}",
            description=f"task-{i}",
            depends_on=[f"n{i-1}"] if i > 0 else [],
        )
        for i in range(n)
    ]
    waves = [[n.node_id] for n in nodes]
    return DagPlan(plan_type="dag", nodes=nodes, waves=waves, complexity_level="L2")


def _make_settings_all_on() -> Settings:
    return Settings(
        enable_llm_complexity=True,
        enable_instance_selector=True,
        enable_llm_node_desc=True,
        enable_llm_node_assign=True,
        enable_runtime_registry=True,
        enable_plan_memory=True,
        agent_heartbeat_interval_seconds=15,
    )


def test_settings_all_phases_can_be_enabled_together():
    s = _make_settings_all_on()
    assert s.enable_llm_complexity is True
    assert s.enable_instance_selector is True
    assert s.enable_llm_node_desc is True
    assert s.enable_llm_node_assign is True
    assert s.enable_runtime_registry is True
    assert s.enable_plan_memory is True
    assert s.agent_heartbeat_interval_seconds == 15


def test_settings_defaults_are_safe_progressive():
    s = Settings()
    assert s.enable_llm_complexity is False
    assert s.enable_instance_selector is True
    assert s.enable_llm_node_desc is False
    assert s.enable_llm_node_assign is False
    assert s.enable_runtime_registry is False
    assert s.enable_plan_memory is False
    assert 5 <= s.agent_heartbeat_interval_seconds <= 300


def test_execution_mode_assigner_sets_mode_on_all_nodes():
    assigner = ExecutionModeAssigner()
    plan = _make_plan(2)
    assigner.assign(plan.nodes, {})
    for n in plan.nodes:
        assert n.execution_mode is not None
        assert n.execution_mode in ("collaborative", "parallel", "solo")


@pytest.mark.asyncio
async def test_builder_v2_all_phases_plan_memory_hit(monkeypatch):
    builder = DagPlanBuilderV2()
    plan = _make_plan(3)

    fake_entry = MagicMock()
    fake_entry.user_query = "similar query about coding"
    fake_entry.dag_plan_json = '{"nodes":[],"waves":[]}'

    fake_mem = MagicMock()
    fake_mem.find_similar = AsyncMock(return_value=[fake_entry])

    from agentportcore.engine.domain.dynamic.services import plan_memory as pm_mod
    monkeypatch.setattr(pm_mod, "get_plan_memory", lambda: fake_mem)

    result = await builder.build_with_plan_memory(plan, user_query="coding task")
    assert result is not None
    assert isinstance(result, DagPlan)


@pytest.mark.asyncio
async def test_builder_v2_enrich_plan_with_llm_all_enabled():
    builder = DagPlanBuilderV2()
    plan = _make_plan(3)

    result = await builder.enrich_plan_with_llm(
        plan,
        user_query="test query about coding",
        complexity_level="L2",
        complexity_source="heuristic",
        complexity_confidence=0.7,
        instance_candidates=None,
        enable_node_desc=True,
        enable_node_assign=True,
    )
    assert result is not None
    assert isinstance(result, DagPlan)