from __future__ import annotations

import copy

from agentportcore.engine.infrastructure.checkpoint.delta_checkpoint import (
    DeltaCheckpointStore,
    diff_states,
    patch_state,
)


class TestDiffStates:
    def test_identical_states_returns_empty(self):
        old = {"a": 1, "b": {"c": 2}}
        new = {"a": 1, "b": {"c": 2}}
        assert diff_states(old, new) == {}

    def test_simple_addition(self):
        old = {"a": 1}
        new = {"a": 1, "b": 2}
        assert diff_states(old, new) == {"b": 2}

    def test_simple_deletion(self):
        old = {"a": 1, "b": 2}
        new = {"a": 1}
        assert diff_states(old, new) == {"b": None}

    def test_simple_modification(self):
        old = {"a": 1}
        new = {"a": 2}
        assert diff_states(old, new) == {"a": 2}

    def test_nested_addition(self):
        old = {"a": {"x": 1}}
        new = {"a": {"x": 1, "y": 2}}
        assert diff_states(old, new) == {"a.y": 2}

    def test_nested_deletion(self):
        old = {"a": {"x": 1, "y": 2}}
        new = {"a": {"x": 1}}
        assert diff_states(old, new) == {"a.y": None}

    def test_list_replacement(self):
        old = {"items": [1, 2, 3]}
        new = {"items": [4, 5]}
        assert diff_states(old, new) == {"items": [4, 5]}


class TestPatchState:
    def test_simple_set(self):
        base = {"a": 1}
        result = patch_state(base, {"b": 2})
        assert result == {"a": 1, "b": 2}

    def test_simple_delete(self):
        base = {"a": 1, "b": 2}
        result = patch_state(base, {"b": None})
        assert result == {"a": 1}

    def test_nested_set(self):
        base = {"a": {"x": 1}}
        result = patch_state(base, {"a.y": 2})
        assert result == {"a": {"x": 1, "y": 2}}

    def test_nested_delete(self):
        base = {"a": {"x": 1, "y": 2}}
        result = patch_state(base, {"a.y": None})
        assert result == {"a": {"x": 1}}

    def test_base_not_mutated(self):
        base = {"a": 1}
        base_copy = copy.deepcopy(base)
        patch_state(base, {"b": 2})
        assert base == base_copy


class TestDeltaCheckpointStore:
    def test_full_checkpoint_first_save(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        loaded = store.load("t1", "cp1")
        assert loaded == {"x": 1}

    def test_delta_chain(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        store.save("t1", "cp2", {"x": 1, "y": 2})
        store.save("t1", "cp3", {"x": 1, "y": 2, "z": 3})

        assert store.load("t1", "cp1") == {"x": 1}
        assert store.load("t1", "cp2") == {"x": 1, "y": 2}
        assert store.load("t1", "cp3") == {"x": 1, "y": 2, "z": 3}

    def test_load_latest_default(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"a": 1})
        store.save("t1", "cp2", {"a": 2})
        assert store.load("t1") == {"a": 2}

    def test_load_nonexistent(self):
        store = DeltaCheckpointStore()
        assert store.load("nope") is None

    def test_list_checkpoints(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        store.save("t1", "cp2", {"x": 2})
        cps = store.list_checkpoints("t1")
        assert len(cps) == 2
        assert cps[0]["checkpoint_id"] == "cp1"
        assert cps[1]["checkpoint_id"] == "cp2"

    def test_delete(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        store.save("t1", "cp2", {"x": 2})
        store.save("t1", "cp3", {"x": 3})
        store.delete("t1", "cp2")
        cps = store.list_checkpoints("t1")
        ids = [c["checkpoint_id"] for c in cps]
        assert ids == ["cp1", "cp2"]
        assert store.load("t1") == {"x": 2}
        assert store.load("t1", "cp3") is None

    def test_compact(self):
        store = DeltaCheckpointStore(max_deltas_per_thread=3, compact_threshold=2)
        store.save("t1", "cp1", {"x": 1})
        store.save("t1", "cp2", {"x": 2})
        store.save("t1", "cp3", {"x": 3})
        store.save("t1", "cp4", {"x": 4})

        loaded = store.load("t1", "cp4")
        assert loaded == {"x": 4}
        assert len(store.list_checkpoints("t1")) == 1

    def test_multiple_threads_isolation(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"a": 1})
        store.save("t2", "cp1", {"b": 2})
        assert store.load("t1", "cp1") == {"a": 1}
        assert store.load("t2", "cp1") == {"b": 2}
        assert store.thread_count() == 2

    def test_estimated_size(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        assert store.estimated_size_bytes() > 0

    def test_total_deltas(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        store.save("t1", "cp2", {"x": 2})
        assert store.total_deltas() == 2

    def test_full_resets_chain(self):
        store = DeltaCheckpointStore()
        store.save("t1", "cp1", {"x": 1})
        store.save("t1", "cp2", {"x": 2})
        store.save("t1", "cp3", {"y": 99}, full=True)
        assert store.load("t1") == {"y": 99}
        assert store.load("t1", "cp1") is None
        assert store.load("t1", "cp2") is None
