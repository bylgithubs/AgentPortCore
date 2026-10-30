from __future__ import annotations

import time

import pytest

from agentportcore.engine.domain.dynamic.services.capability_graph import (
    AgentCapabilityGraph,
)


class TestAgentCapabilityGraph:
    def test_record_execution_basic(self):
        g = AgentCapabilityGraph()
        g.record_execution(slug="searcher", instance_id="inst-1", success=True, latency_ms=120.0)
        g.record_execution(slug="searcher", instance_id="inst-1", success=False, latency_ms=300.0)
        snap = g.get_snapshot("searcher", "inst-1")
        assert snap.success_count_24h == 1
        assert snap.fail_count_24h == 1
        assert snap.success_rate == 0.5

    def test_heartbeat_and_sweep(self):
        g = AgentCapabilityGraph()
        g.register_heartbeat(slug="agent-a", instance_id="i1", capabilities=["a", "b"], runtime_load=0.4)
        snap = g.get_snapshot("agent-a", "i1")
        assert snap.runtime_load == 0.4
        assert snap.last_seen_ts > 0
        assert "a" in snap.capabilities

        removed = g.sweep_offline(ttl_seconds=0.0)
        assert "agent-a:i1" in removed

    def test_rank_candidates_filters_overwhelmingly_failed(self):
        g = AgentCapabilityGraph()
        g.record_execution(slug="good", instance_id="i1", success=True, latency_ms=50.0)
        g.record_execution(slug="bad", instance_id="i1", success=True, latency_ms=100.0)
        g.record_execution(slug="bad", instance_id="i1", success=False, latency_ms=999.0)
        g.record_execution(slug="bad", instance_id="i1", success=False, latency_ms=999.0)
        ranked = g.rank_candidates(["good", "bad", "unknown"], exclude_failed=True)
        slugs = [r[0] for r in ranked]
        assert "good" in slugs

    def test_runtime_load_clamped_via_heartbeat(self):
        g = AgentCapabilityGraph()
        g.register_heartbeat(slug="x", instance_id="i1", runtime_load=1.5)
        snap_x = g.get_snapshot("x", "i1")
        assert snap_x.runtime_load == 1.0

        g.register_heartbeat(slug="y", runtime_load=-0.1)
        snap_y = g.get_snapshot("y")
        assert snap_y.runtime_load == 0.0

    def test_update_runtime_load_on_existing_entry(self):
        g = AgentCapabilityGraph()
        g.register_heartbeat(slug="z", instance_id="i1", runtime_load=0.5)
        g.update_runtime_load(slug="z", instance_id="i1", runtime_load=2.0)
        snap = g.get_snapshot("z", "i1")
        assert snap.runtime_load == 1.0

    def test_list_instances(self):
        g = AgentCapabilityGraph()
        g.register_heartbeat(slug="a", instance_id="i1")
        g.register_heartbeat(slug="a", instance_id="i2")
        g.register_heartbeat(slug="b", instance_id="i1")
        all_inst = g.list_instances()
        a_inst = g.list_instances("a")
        assert len(all_inst) == 3
        assert len(a_inst) == 2

    def test_unregister(self):
        g = AgentCapabilityGraph()
        g.register_heartbeat(slug="a", instance_id="i1")
        g.unregister(slug="a", instance_id="i1")
        snap = g.get_snapshot("a", "i1")
        assert snap.last_seen_ts == 0.0

    def test_dump(self):
        g = AgentCapabilityGraph()
        g.register_heartbeat(slug="s1", instance_id="i1", capabilities=["c1"])
        g.record_execution(slug="s1", instance_id="i1", success=True, latency_ms=10.0)
        dump = g.dump()
        assert "s1:i1" in dump
        assert dump["s1:i1"]["success_count_24h"] == 1