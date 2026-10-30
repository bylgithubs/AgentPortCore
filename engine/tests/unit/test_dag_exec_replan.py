from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.domain.dynamic.services.replanner import (
    Replanner,
    ReplanningStrategy,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession


def _make_simple_plan(n_nodes: int = 3) -> DagPlan:
    nodes: list[DagNode] = []
    waves: list[list[str]] = []
    for i in range(n_nodes):
        nodes.append(
            DagNode(
                node_id=f"n{i}",
                agent_slug=f"agent-{chr(97 + (i % 3))}",
                description=f"task-{i}",
                depends_on=[f"n{i-1}"] if i > 0 else [],
            )
        )
    waves.append(["n0"])
    for i in range(1, n_nodes):
        waves.append([f"n{i}"])
    return DagPlan(
        plan_type="dag",
        nodes=nodes,
        waves=waves,
        complexity_level="L2",
    )


def _make_session(plan: DagPlan, **kwargs) -> DagSession:
    base: dict = dict(
        dag_thread_id="thread-test",
        dag_plan=plan,
        user_query="test query",
    )
    base.update(kwargs)
    return DagSession(**base)


class TestDagExecReplanPath:
    def test_replanner_s1_retry_preserves_deps_of_successors(self):
        plan = _make_simple_plan(3)
        session = _make_session(plan)
        rp = Replanner(max_replans=2)

        new_plan = rp.execute_retry_same_agent(session, "n0")
        assert new_plan is not None
        assert "n0" not in new_plan.node_map
        assert "n0_retry_1" in new_plan.node_map
        n1 = new_plan.node_map["n1"]
        assert "n0_retry_1" in n1.depends_on
        n2 = new_plan.node_map["n2"]
        assert "n1" in n2.depends_on

    def test_replanner_s1_wave_reflects_retry_node(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner(max_replans=1)

        new_plan = rp.execute_retry_same_agent(session, "n0")
        assert new_plan is not None
        flat = {nid for wave in new_plan.waves for nid in wave}
        assert flat == {"n0_retry_1", "n1"}

    def test_replanner_select_strategy_timeout_picks_s1(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()

        s = rp.select_strategy(session, "n1", reason="connection timeout after 30s")
        assert s == ReplanningStrategy.S1_RETRY_SAME

    def test_replanner_select_strategy_missing_capability_picks_s2(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()

        s = rp.select_strategy(session, "n1", reason="agent cannot handle sql_generation")
        assert s == ReplanningStrategy.S2_SWITCH_AGENT

    def test_replanner_select_strategy_skip_picks_s3(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()

        s = rp.select_strategy(session, "n1", reason="skip this optional reporting step")
        assert s == ReplanningStrategy.S3_SKIP_NODE

    def test_replanner_select_strategy_topology_picks_s4(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()

        s = rp.select_strategy(session, "n1", reason="topology cycle detected after replan")
        assert s == ReplanningStrategy.S4_REWRITE_SUBGRAPH

    def test_replanner_select_strategy_signature_uses_kwargs(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()
        spy = MagicMock(wraps=rp.select_strategy)
        s = spy(session, "n0", reason="connection timeout")
        spy.assert_called_once_with(session, "n0", reason="connection timeout")
        assert s == ReplanningStrategy.S1_RETRY_SAME

    def test_s3_skip_propagates_dep_removal_to_children(self):
        plan = _make_simple_plan(3)
        session = _make_session(plan)
        rp = Replanner()

        new_plan = rp.execute_skip_node(session, "n0")
        assert new_plan is not None
        n1 = new_plan.node_map["n1"]
        assert "n0" not in n1.depends_on
        assert n1.depends_on == []

    def test_s2_fallback_candidates_filters_existing_slugs(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()
        fallback = rp._get_fallback_candidates(
            session, "n0", available_candidates=["agent-a", "agent-b", "agent-c"]
        )
        assert fallback == ["agent-c"]

    def test_s2_fallback_candidates_returns_generic_pool_when_no_provider(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()
        fallback = rp._get_fallback_candidates(session, "n0")
        assert "agent-a" not in fallback
        assert len(fallback) >= 1

    @pytest.mark.asyncio
    async def test_s2_switch_agent_replaces_node(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()
        new_plan = await rp.execute_switch_agent(session, "n0", reason="cannot handle this capability")
        assert new_plan is not None
        assert "n0" not in new_plan.node_map
        assert any(n.node_id.startswith("n0_switch_") for n in new_plan.nodes)

    @pytest.mark.asyncio
    async def test_s2_switch_agent_nonexistent_node(self):
        plan = _make_simple_plan(2)
        session = _make_session(plan)
        rp = Replanner()
        new_plan = await rp.execute_switch_agent(session, "xxx", reason="test")
        assert new_plan is None

    @pytest.mark.asyncio
    async def test_publish_replan_event_payload_shape(self, monkeypatch):
        from agentportcore.engine.application.use_cases.dag_exec import _publish_replan_event
        from agentportcore.engine.application import deps

        captured: list[tuple[str, str, dict]] = []

        async def _fake_publish(run_id: str, event: str, payload: dict):
            captured.append((run_id, event, payload))

        monkeypatch.setattr(deps.event_bus, "publish", _fake_publish)

        new_plan = _make_simple_plan(2)
        await _publish_replan_event(
            run_id="run-1",
            failed_node="n0",
            new_plan=new_plan,
            replan_count=1,
            strategy="S1_RETRY_SAME",
            reason="connection timeout",
        )

        assert len(captured) >= 1
        _, event, payload = captured[-1]
        assert event == "dag_replan_triggered"
        assert payload["failed_node"] == "n0"
        assert payload["failed_reason"] == "connection timeout"
        assert payload["replan_strategy"] == "S1_RETRY_SAME"
        assert payload["attempt"] == 1
        assert payload["new_nodes_count"] == 2

    @pytest.mark.asyncio
    async def test_publish_replan_event_none_plan_emits_noop(self, monkeypatch):
        from agentportcore.engine.application.use_cases.dag_exec import _publish_replan_event
        from agentportcore.engine.application import deps
        from agentportcore.engine.infrastructure import metrics

        incr_calls: list[dict] = []

        async def _fake_publish(*a, **kw):
            pass

        monkeypatch.setattr(deps.event_bus, "publish", _fake_publish)
        monkeypatch.setattr(metrics, "incr", lambda name, labels=None: incr_calls.append({"name": name, "labels": labels}))

        await _publish_replan_event(
            run_id="run-2",
            failed_node="n0",
            new_plan=None,
            replan_count=1,
        )

        metric = incr_calls[-1]
        assert metric["name"] == "agentportcore_replan_strategy_selected"
        assert metric["labels"]["strategy"] == "noop"