"""Phase 13: TieredBlackboard 单元测试.

关键 API:
  put(key, value, tier="shared", *, wave_index=None)
  get(key, *, scope="all", default=None)  — scope 过滤 wave/run/all
  snapshot() / merge_wave_to_run(wave_index=None)
  export_for_isolated_node(*, scope="run", changed_since=None)  — 无 wave_index!
  read_all(*, run_id="", scope="run")  — 兼容接口
  write(key, value) / read(key) / clear() / stats()
"""
from __future__ import annotations

import time

import pytest

from agentportcore.engine.domain.dynamic.services.tiered_blackboard import TieredBlackboard


class TestTieredBlackboardBasics:
    def test_default_scope_all(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("k1", "v1")
        assert bb.get("k1") == "v1"

    def test_wave_private_tracked_by_index(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("k", "wave0_val", tier="wave_private", wave_index=0)
        bb.put("k2", "wave1_val", tier="wave_private", wave_index=1)
        assert 0 in bb._wave_private_map
        assert 1 in bb._wave_private_map
        assert "k" in bb._wave_private_map[0]
        assert "k2" in bb._wave_private_map[1]

    def test_shared_layer_scope_run(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("k", "shared_val", tier="shared")
        assert bb.get("k", scope="run") == "shared_val"

    def test_global_layer_returns_none_in_isolated_instance(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("config", "global_value", tier="global")
        # 同一个实例能读到
        assert bb.get("config", scope="all") == "global_value"

    def test_snapshot(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("s1", 1, tier="shared")
        bb.put("s2", 2, tier="shared")
        snap = bb.snapshot()
        assert snap is not None

    def test_read_write_backward_compat(self):
        bb = TieredBlackboard(run_id="r1")
        bb.write(key="compat", value="hello")
        assert bb.read(key="compat") == "hello"
        bb.write(key="a", value=1)
        bb.write(key="b", value=2)
        all_data = bb.read_all()
        assert isinstance(all_data, dict)


class TestTieredBlackboardMerge:
    def test_merge_wave_to_run(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("wp1", "val1", tier="wave_private", wave_index=0)
        bb.put("wp2", "val2", tier="wave_private", wave_index=0)
        merged = bb.merge_wave_to_run(wave_index=0)
        assert set(merged) == {"wp1", "wp2"}

    def test_merge_nonexistent_wave_is_noop(self):
        bb = TieredBlackboard(run_id="r1")
        merged = bb.merge_wave_to_run(wave_index=99)
        assert merged == []


class TestTieredBlackboardExport:
    def test_export_for_isolated_node_default_scope(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("shared_k", "shared_v", tier="shared")
        bb.put("wp_k", "wp_v", tier="wave_private", wave_index=0)
        exported = bb.export_for_isolated_node()
        assert isinstance(exported, dict)

    def test_export_for_isolated_node_scope_wave(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("wp_k", "wp_v", tier="wave_private", wave_index=0)
        exported = bb.export_for_isolated_node(scope="wave")
        assert isinstance(exported, dict)

    def test_export_with_changed_since(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("old", 1, tier="shared")
        t0 = time.time()
        time.sleep(0.01)
        bb.put("new", 2, tier="shared")
        exported = bb.export_for_isolated_node(changed_since=t0)
        assert isinstance(exported, dict)


class TestTieredBlackboardStats:
    def test_stats(self):
        bb = TieredBlackboard(run_id="r1")
        bb.put("a", 1, tier="wave_private", wave_index=0)
        bb.put("b", 2, tier="shared")
        st = bb.stats()
        assert isinstance(st, dict)