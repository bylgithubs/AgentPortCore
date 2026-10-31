"""Phase 17: DeltaCheckpointStore (内存版) 单元测试.

关键: _checkpoints 是 dict[run_id, dict[iteration, RunDelta]]
  save_baseline / save_delta(async) / replay_to(async) / latest_checkpoint_iteration / clear_run / stats
  stats() 返回 {'total_runs', 'total_deltas'}
  latest_checkpoint_iteration 无数据时返回 -1
"""
from __future__ import annotations

import pytest

from agentportcore.engine.infrastructure.checkpoint.delta_store import (
    DeltaCheckpointStore,
    NodeStatusChange,
    RunDelta,
    SupervisorStateSnapshot,
)


@pytest.fixture()
def store() -> DeltaCheckpointStore:
    return DeltaCheckpointStore()


class TestNodeStatusChangeEntity:
    def test_defaults(self):
        nc = NodeStatusChange(node_id="n1", old_status="pending", new_status="running")
        assert nc.latency_ms == 0.0
        assert nc.error == ""
        assert nc.output_key is None


class TestRunDeltaEntity:
    def test_defaults(self):
        d = RunDelta(iteration=1)
        assert d.dag_node_status_changes == {}
        assert d.replan_patch_applied is False
        assert d.supervisor_decision == "CONTINUE"


class TestSupervisorStateSnapshotEntity:
    def test_defaults(self):
        s = SupervisorStateSnapshot(run_id="r1")
        assert s.iteration == 0
        assert s.checkpoint_id == ""
        assert s.total_iterations == 0
        assert s.supervisor_decision is None


class TestDeltaCheckpointStore:
    def test_save_baseline(self, store):
        store.save_baseline("r1", {"nodes": ["a", "b"]})
        assert "r1" in store._baselines

    @pytest.mark.asyncio
    async def test_save_and_replay_delta(self, store):
        store.save_baseline("r1", {"nodes": ["a", "b"]})
        delta = RunDelta(
            iteration=1,
            dag_node_status_changes={
                "a": NodeStatusChange(node_id="a", old_status="pending", new_status="completed"),
            },
            supervisor_decision="CONTINUE",
        )
        await store.save_delta("r1", delta)
        snap = await store.replay_to("r1", 1)
        assert snap is not None
        assert snap.run_id == "r1"
        assert snap.supervisor_decision == "CONTINUE"

    @pytest.mark.asyncio
    async def test_replay_nonexistent_run(self, store):
        snap = await store.replay_to("ghost", 1)
        assert snap is None

    @pytest.mark.asyncio
    async def test_replay_cumulative_changes(self, store):
        store.save_baseline("r2", {})
        d1 = RunDelta(
            iteration=1,
            dag_node_status_changes={
                "x": NodeStatusChange(node_id="x", old_status="pending", new_status="running"),
            },
        )
        d2 = RunDelta(
            iteration=2,
            dag_node_status_changes={
                "x": NodeStatusChange(node_id="x", old_status="running", new_status="completed"),
                "y": NodeStatusChange(node_id="y", old_status="pending", new_status="failed"),
            },
            supervisor_decision="REPLAN",
        )
        await store.save_delta("r2", d1)
        await store.save_delta("r2", d2)
        snap = await store.replay_to("r2", 2)
        assert snap is not None
        assert snap.supervisor_decision == "REPLAN"

    @pytest.mark.asyncio
    async def test_latest_checkpoint_iteration(self, store):
        assert store.latest_checkpoint_iteration("newrun") == -1
        store.save_baseline("newrun", {})
        await store.save_delta("newrun", RunDelta(iteration=1))
        await store.save_delta("newrun", RunDelta(iteration=3))
        assert store.latest_checkpoint_iteration("newrun") == 3

    def test_clear_run(self, store):
        store.save_baseline("r3", {})
        store.clear_run("r3")
        assert "r3" not in store._checkpoints
        assert "r3" not in store._baselines

    def test_stats(self, store):
        store.save_baseline("s1", {})
        store.save_baseline("s2", {})
        stats = store.stats()
        assert stats.get("total_runs") >= 2


class TestDeltaCheckpointStoreSingleton:
    def test_instance_method(self):
        s1 = DeltaCheckpointStore.instance()
        s2 = DeltaCheckpointStore.instance()
        assert s1 is s2