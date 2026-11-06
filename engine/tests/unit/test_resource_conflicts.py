from __future__ import annotations

from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts


def test_no_conflicts_independent_tasks():
    plan = {
        "tasks": [
            {"task_id": "t1", "description": "read from users table", "depends_on": []},
            {"task_id": "t2", "description": "read from orders table", "depends_on": []},
        ]
    }
    conflicts = detect_resource_conflicts(plan)
    assert conflicts == []


def test_write_write_conflict_same_table():
    plan = {
        "tasks": [
            {"task_id": "t1", "description": "update users set name", "depends_on": []},
            {"task_id": "t2", "description": "delete from users", "depends_on": []},
        ]
    }
    conflicts = detect_resource_conflicts(plan)
    assert len(conflicts) >= 1
    assert all(c["type"] == "write-write" for c in conflicts)
    assert {"t1", "t2"} == {conflicts[0]["task_a"], conflicts[0]["task_b"]}


def test_write_read_conflict():
    plan = {
        "tasks": [
            {"task_id": "t1", "description": "update users set name", "depends_on": []},
            {"task_id": "t2", "description": "select from users", "depends_on": []},
        ]
    }
    conflicts = detect_resource_conflicts(plan)
    types = {c["type"] for c in conflicts}
    assert "write-read" in types


def test_no_conflict_when_dependency_exists():
    plan = {
        "tasks": [
            {"task_id": "t1", "description": "update users set name", "depends_on": []},
            {"task_id": "t2", "description": "update users set name", "depends_on": ["t1"]},
        ]
    }
    conflicts = detect_resource_conflicts(plan)
    assert conflicts == []


def test_empty_plan_returns_empty():
    assert detect_resource_conflicts({"tasks": []}) == []
    assert detect_resource_conflicts({}) == []


def test_conflict_does_not_cross_dependency_chain():
    plan = {
        "tasks": [
            {"task_id": "t1", "description": "update users set name", "depends_on": []},
            {"task_id": "t2", "description": "select from users", "depends_on": ["t1"]},
            {"task_id": "t3", "description": "update users set name", "depends_on": ["t2"]},
        ]
    }
    conflicts = detect_resource_conflicts(plan)
    assert conflicts == []