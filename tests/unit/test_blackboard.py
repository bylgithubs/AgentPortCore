from __future__ import annotations

from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

RUN_ID = "test-run-1"


def test_blackboard_write_read():
    bb = ExecutionBlackboard()
    bb.write(run_id=RUN_ID, key="key1", value="value1", writer="tester")
    bb.write(run_id=RUN_ID, key="key2", value={"nested": True}, writer="tester")

    assert bb.read(run_id=RUN_ID, key="key1") == "value1"
    assert bb.read(run_id=RUN_ID, key="key2") == {"nested": True}
    assert bb.read(run_id=RUN_ID, key="nonexistent") is None


def test_blackboard_overwrite():
    bb = ExecutionBlackboard()
    bb.write(run_id=RUN_ID, key="counter", value=0, writer="tester")
    bb.write(run_id=RUN_ID, key="counter", value=42, writer="tester")
    assert bb.read(run_id=RUN_ID, key="counter") == 42


def test_blackboard_snapshot():
    bb = ExecutionBlackboard()
    bb.write(run_id=RUN_ID, key="a", value=1, writer="tester")
    bb.write(run_id=RUN_ID, key="b", value=2, writer="tester")
    snapshot = bb.snapshot(run_id=RUN_ID)
    assert "a" in snapshot
    assert "b" in snapshot


def test_blackboard_event_subscription():
    bb = ExecutionBlackboard()
    events: list[tuple] = []

    def _cb(key, value, writer, version):
        events.append((key, value, writer, version))

    bb.subscribe(run_id=RUN_ID, key="trigger", callback=_cb)
    bb.write(run_id=RUN_ID, key="trigger", value="yes", writer="tester")
    assert len(events) >= 1
    assert events[0][0] == "trigger"
    assert events[0][1] == "yes"


def test_blackboard_read_default():
    bb = ExecutionBlackboard()
    assert bb.read(run_id=RUN_ID, key="missing", default="fallback") == "fallback"


def test_blackboard_cas_version_reject():
    bb = ExecutionBlackboard()
    bb.write(run_id=RUN_ID, key="cas_test", value="v1", writer="a")
    ok = bb.write(run_id=RUN_ID, key="cas_test", value="v2", writer="b", expected_version=99)
    assert ok is False


def test_blackboard_cas_version_accept():
    bb = ExecutionBlackboard()
    bb.write(run_id=RUN_ID, key="cas_ok", value="v1", writer="a")
    snap = bb.snapshot(run_id=RUN_ID)
    current_version = snap["cas_ok"]["version"]
    ok = bb.write(run_id=RUN_ID, key="cas_ok", value="v2", writer="b", expected_version=current_version)
    assert ok is True
    assert bb.read(run_id=RUN_ID, key="cas_ok") == "v2"


def test_export_for_isolated_node_limit_default():
    bb = ExecutionBlackboard()
    for i in range(2000):
        bb.write(run_id=RUN_ID, key=f'k{i}', value='x' * 1000, writer='tester')
    try:
        bb.export_for_isolated_node(run_id=RUN_ID)
    except ValueError as e:
        assert 'too large' in str(e)
        return
    assert False, 'Expected ValueError for oversized snapshot'


def test_export_for_isolated_node_limit_via_selected_keys():
    bb = ExecutionBlackboard()
    for i in range(2000):
        bb.write(run_id=RUN_ID, key=f'k{i}', value='x' * 1000, writer='tester')
    sliced = bb.export_for_isolated_node(run_id=RUN_ID, selected_keys=['k0', 'k1'])
    assert 'k0' in sliced
    assert 'k1' in sliced
    assert len(sliced) == 2


def test_export_for_isolated_node_null_run_returns_empty():
    bb = ExecutionBlackboard()
    bb.write(run_id=RUN_ID, key='a', value=1, writer='tester')
    assert bb.export_for_isolated_node(run_id=None) == {}


def test_resolve_snapshot_limit_default():
    bb = ExecutionBlackboard()
    assert bb._resolve_snapshot_limit() == bb.MAX_SNAPSHOT_BYTES


def test_resolve_snapshot_limit_with_small_env(monkeypatch):
    monkeypatch.setenv('AGENTPORTCORE_BLACKBOARD_MAX_SNAPSHOT_BYTES', '1024')
    # settings 单例可能缓存, 用 new 实例验证 env 已被读到
    from agentportcore.engine.config.settings import Settings
    import os
    s = Settings()
    assert s.blackboard_max_snapshot_bytes == 1024


def test_import_from_isolated_node_basic():
    bb = ExecutionBlackboard()
    parent_run = "parent-1"
    child_run = "child-1"

    bb.write(run_id=parent_run, key="existing", value="parent-val", writer="parent")
    bb.write(run_id=child_run, key="result", value="42", writer="child")
    bb.write(run_id=child_run, key="status", value="done", writer="child")

    bb.import_from_isolated_node(run_id=parent_run, source_run_id=child_run)

    snap = bb.snapshot(run_id=parent_run)
    assert "existing" in snap
    assert "isolated_result" in snap
    assert "isolated_status" in snap
    assert snap["isolated_result"]["value"] == "42"
    assert snap["isolated_result"]["written_by"] == "isolated_import"


def test_import_from_isolated_node_custom_prefix():
    bb = ExecutionBlackboard()
    parent_run = "parent-2"
    child_run = "child-2"

    bb.write(run_id=child_run, key="data", value=[1, 2, 3], writer="child")

    bb.import_from_isolated_node(run_id=parent_run, source_run_id=child_run, key_prefix="child_")

    snap = bb.snapshot(run_id=parent_run)
    assert "child_data" in snap
    assert snap["child_data"]["value"] == [1, 2, 3]


def test_import_from_isolated_node_none_source_noop():
    bb = ExecutionBlackboard()
    bb.write(run_id="r1", key="k", value="v", writer="w")
    bb.import_from_isolated_node(run_id="r1", source_run_id=None)
    snap = bb.snapshot(run_id="r1")
    assert len(snap) == 1
    assert "k" in snap

