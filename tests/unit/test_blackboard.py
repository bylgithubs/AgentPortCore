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
