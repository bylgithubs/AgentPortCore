from __future__ import annotations

from agentportcore.engine.planning.conflict_management import (
    Conflict,
    ConflictManager,
)


def test_detect_circular_dependency():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": ["t2"]},
            {"task_id": "t2", "depends_on": ["t1"]},
        ]
    }
    mgr = ConflictManager()
    conflicts = mgr.detect_all(plan)
    types = {c.conflict_type for c in conflicts}
    assert "circular_dependency" in types


def test_detect_goal_conflict_delete_vs_create():
    plan = {
        "tasks": [
            {"task_id": "t1", "description": "delete the user record", "depends_on": []},
            {"task_id": "t2", "description": "create a new user", "depends_on": []},
        ]
    }
    mgr = ConflictManager()
    conflicts = mgr.detect_all(plan)
    types = {c.conflict_type for c in conflicts}
    assert "goal_conflict" in types


def test_detect_data_conflict_overlapping_outputs_no_dep():
    plan = {
        "tasks": [
            {"task_id": "t1", "outputs": ["result"], "depends_on": []},
            {"task_id": "t2", "outputs": ["result"], "depends_on": []},
        ]
    }
    mgr = ConflictManager()
    conflicts = mgr.detect_all(plan)
    types = {c.conflict_type for c in conflicts}
    assert "data_conflict" in types


def test_no_data_conflict_when_dependency_exists():
    plan = {
        "tasks": [
            {"task_id": "t1", "outputs": ["result"], "depends_on": []},
            {"task_id": "t2", "outputs": ["result"], "depends_on": ["t1"]},
        ]
    }
    mgr = ConflictManager()
    conflicts = mgr.detect_all(plan)
    types = {c.conflict_type for c in conflicts}
    assert "data_conflict" not in types


def test_resolve_circular_dependency_uses_replan():
    mgr = ConflictManager()
    conflict = Conflict(
        conflict_type="circular_dependency",
        description="cycle",
        involved_tasks=["t1", "t2"],
    )
    resolution = mgr.resolve(conflict)
    assert resolution.strategy == "replan"
    assert resolution.resolved is True


def test_resolve_resource_contention_uses_serialize():
    mgr = ConflictManager()
    conflict = Conflict(
        conflict_type="resource_contention",
        description="ww conflict",
        involved_tasks=["t1", "t2"],
    )
    resolution = mgr.resolve(conflict)
    assert resolution.strategy == "serialize"
    assert resolution.resolved is True


def test_resolve_data_conflict_uses_arbitrate():
    mgr = ConflictManager()
    conflict = Conflict(
        conflict_type="data_conflict",
        description="overlap",
        involved_tasks=["t1", "t2"],
    )
    resolution = mgr.resolve(conflict)
    assert resolution.strategy == "arbitrate"
    assert resolution.resolved is True


def test_arbitrate_picks_highest_priority():
    mgr = ConflictManager(arbitration_priority={"t1": 5, "t2": 10})
    conflict = Conflict(
        conflict_type="resource_contention",
        description="",
        involved_tasks=["t1", "t2"],
    )
    winner = mgr._arbitrate(conflict)
    assert winner == "t2"


def test_detect_all_empty_plan():
    mgr = ConflictManager()
    assert mgr.detect_all({"tasks": []}) == []
    assert mgr.detect_all({}) == []