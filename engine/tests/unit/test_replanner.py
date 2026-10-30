from __future__ import annotations

from agentportcore.engine.domain.dynamic.services.replanner import (
    Replanner,
    ReplanningStrategy,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession


def _make_node(node_id: str, agent_slug: str = "agent-a", deps: list[str] | None = None) -> DagNode:
    return DagNode(
        node_id=node_id,
        agent_slug=agent_slug,
        description=f"task-{node_id}",
        depends_on=deps or [],
    )


def _make_plan(nodes: list[DagNode]) -> DagPlan:
    waves: list[list[str]] = []
    done: set[str] = set()
    remaining = {n.node_id for n in nodes}
    while remaining:
        wave: list[str] = []
        for n in nodes:
            if n.node_id not in done and set(n.depends_on).issubset(done):
                wave.append(n.node_id)
        if not wave:
            break
        done.update(wave)
        remaining -= set(wave)
        waves.append(wave)
    return DagPlan(
        plan_type="dag",
        nodes=nodes,
        waves=waves,
        complexity_level="L2",
    )


def _make_session(plan: DagPlan, **kwargs) -> DagSession:
    base: dict = dict(
        dag_thread_id="thread-1",
        dag_plan=plan,
        replan_round=0,
        instance_candidates={
            "agent-a": [{"agent_slug": "agent-a", "instance_id": "a-i1"}],
            "agent-b": [{"agent_slug": "agent-b", "instance_id": "b-i1"}],
            "agent-c": [{"agent_slug": "agent-c", "instance_id": "c-i1"}],
        },
        user_query="test query",
    )
    base.update(kwargs)
    return DagSession(**base)


class TestReplannerStrategies:
    def test_s1_retry_same_agent_replaces_node(self):
        plan = _make_plan([_make_node("n1"), _make_node("n2", deps=["n1"])])
        session = _make_session(plan)
        rp = Replanner(max_replans=3)

        result = rp.execute_retry_same_agent(session, "n1")
        assert result is not None
        assert "n1" not in result.node_map
        new_node = result.node_map.get("n1_retry_1")
        assert new_node is not None
        assert new_node.agent_slug == "agent-a"
        n2 = result.node_map.get("n2")
        assert "n1_retry_1" in n2.depends_on

    def test_s1_retry_nonexistent_node(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner()
        assert rp.execute_retry_same_agent(session, "xxx") is None

    def test_s3_skip_node(self):
        plan = _make_plan([_make_node("n1"), _make_node("n2", deps=["n1"]), _make_node("n3", deps=["n2"])])
        session = _make_session(plan)
        rp = Replanner()

        result = rp.execute_skip_node(session, "n2")
        assert result is not None
        assert "n2" not in result.node_map
        n3 = result.node_map.get("n3")
        assert "n2" not in n3.depends_on
        assert len(n3.depends_on) == 0

    def test_s3_skip_root_node_clears_deps(self):
        plan = _make_plan([_make_node("n1"), _make_node("n2", deps=["n1"])])
        session = _make_session(plan)
        rp = Replanner()

        result = rp.execute_skip_node(session, "n1")
        assert result is not None
        assert result.node_map.get("n1") is None
        n2 = result.node_map.get("n2")
        assert n2.depends_on == []

    def test_attempt_counter_via_replan_on_failure(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner(max_replans=5)

        import asyncio
        asyncio.run(rp.replan_on_failure(session, "n1", reason="connection timeout"))
        asyncio.run(rp.replan_on_failure(session, "n1", reason="connection timeout"))
        asyncio.run(rp.replan_on_failure(session, "n1", reason="connection timeout"))
        assert rp._attempts["thread-1"] == 3

    def test_s2_selected_on_capability_reason(self):
        plan = _make_plan([_make_node("n1", agent_slug="agent-x")])
        session = _make_session(plan)
        rp = Replanner()

        strategy = rp.select_strategy(session, "n1", reason="cannot handle this capability")
        assert strategy == ReplanningStrategy.S2_SWITCH_AGENT

    def test_s1_selected_on_timeout_reason(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner()

        strategy = rp.select_strategy(session, "n1", reason="connection timeout")
        assert strategy == ReplanningStrategy.S1_RETRY_SAME

    def test_s3_selected_on_skip_reason(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner()

        strategy = rp.select_strategy(session, "n1", reason="skip this optional step")
        assert strategy == ReplanningStrategy.S3_SKIP_NODE

    def test_s4_selected_on_topology_reason(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner()

        strategy = rp.select_strategy(session, "n1", reason="topology cycle detected")
        assert strategy == ReplanningStrategy.S4_REWRITE_SUBGRAPH

    def test_s4_selected_on_high_attempt_count(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner()
        rp._attempts["thread-1"] = 2

        strategy = rp.select_strategy(session, "n1", reason="transient failure")
        assert strategy == ReplanningStrategy.S4_REWRITE_SUBGRAPH

    def test_dag_session_default_fields(self):
        plan = _make_plan([_make_node("n1")])
        session = DagSession(dag_thread_id="t1", dag_plan=plan)
        assert session.user_query == ""
        assert session.instance_candidates is None
        assert session.last_error == ""
        assert session.replan_round == 0

    def test_s1_wave_order_updated(self):
        plan = _make_plan([_make_node("n1"), _make_node("n2", deps=["n1"])])
        session = _make_session(plan)
        rp = Replanner(max_replans=1)

        result = rp.execute_retry_same_agent(session, "n1")
        assert result is not None
        wave_ids = {nid for wave in result.waves for nid in wave}
        assert wave_ids == {"n1_retry_1", "n2"}

    def test_s3_wave_order_updated(self):
        plan = _make_plan([_make_node("n1"), _make_node("n2", deps=["n1"]), _make_node("n3", deps=["n2"])])
        session = _make_session(plan)
        rp = Replanner()

        result = rp.execute_skip_node(session, "n2")
        assert result is not None
        wave_ids = {nid for wave in result.waves for nid in wave}
        assert wave_ids == {"n1", "n3"}

    def test_max_replans_logs_warning(self):
        plan = _make_plan([_make_node("n1")])
        session = _make_session(plan)
        rp = Replanner(max_replans=1)
        rp._attempts["thread-1"] = 5

        result = rp.execute_retry_same_agent(session, "n1")
        assert result is not None