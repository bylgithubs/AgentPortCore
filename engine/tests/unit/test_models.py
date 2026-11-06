from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentportcore.engine.planning.models import TaskPlan, TaskSpec


class TestTaskSpec:
    def test_valid_task_spec(self):
        t = TaskSpec(task_id="t1", description="do work", agent_slug="primary")
        assert t.task_id == "t1"
        assert t.can_parallel is True
        assert t.depends_on == []
        assert t.expected_output is None

    def test_invalid_task_id_pattern(self):
        with pytest.raises(ValidationError):
            TaskSpec(task_id="invalid", description="do work", agent_slug="primary")

    def test_description_too_short(self):
        with pytest.raises(ValidationError):
            TaskSpec(task_id="t1", description="x", agent_slug="primary")

    def test_description_too_long(self):
        with pytest.raises(ValidationError):
            TaskSpec(task_id="t1", description="x" * 501, agent_slug="primary")

    def test_agent_slug_required(self):
        with pytest.raises(ValidationError):
            TaskSpec(task_id="t1", description="do work")


class TestTaskPlan:
    def _make_tasks(self, n: int = 3) -> list[TaskSpec]:
        return [
            TaskSpec(task_id=f"t{i}", description=f"task {i}", agent_slug="primary")
            for i in range(1, n + 1)
        ]

    def test_valid_plan(self):
        tasks = self._make_tasks(3)
        plan = TaskPlan(tasks=tasks, synthesis_task_id="t3", reasoning="test plan")
        assert len(plan.tasks) == 3
        assert plan.synthesis_task_id == "t3"

    def test_duplicate_task_ids_rejected(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="primary"),
            TaskSpec(task_id="t1", description="task 2", agent_slug="primary"),
        ]
        with pytest.raises(ValidationError, match="Duplicate task_ids"):
            TaskPlan(tasks=tasks, synthesis_task_id="t1", reasoning="dup")

    def test_dangling_dependency_rejected(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="primary", depends_on=["t99"]),
        ]
        with pytest.raises(ValidationError, match="depends on unknown"):
            TaskPlan(tasks=tasks, synthesis_task_id="t1", reasoning="dangling")

    def test_cyclic_dependency_rejected(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="primary", depends_on=["t2"]),
            TaskSpec(task_id="t2", description="task 2", agent_slug="primary", depends_on=["t1"]),
        ]
        with pytest.raises(ValidationError, match="cyclic dependency"):
            TaskPlan(tasks=tasks, synthesis_task_id="t2", reasoning="cycle")

    def test_synthesis_task_id_must_exist(self):
        tasks = self._make_tasks(2)
        with pytest.raises(ValidationError, match="synthesis_task_id.*not found"):
            TaskPlan(tasks=tasks, synthesis_task_id="t99", reasoning="bad synth")

    def test_synthesis_cannot_be_dependency(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="primary"),
            TaskSpec(task_id="t2", description="task 2", agent_slug="primary", depends_on=["t1"]),
        ]
        with pytest.raises(ValidationError, match="depends on synthesis_task_id"):
            TaskPlan(tasks=tasks, synthesis_task_id="t1", reasoning="synth dep")

    def test_empty_agent_slug_rejected(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="  "),
        ]
        with pytest.raises(ValidationError, match="empty agent_slug"):
            TaskPlan(tasks=tasks, synthesis_task_id="t1", reasoning="empty slug")

    def test_topo_order(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="primary"),
            TaskSpec(task_id="t2", description="task 2", agent_slug="primary", depends_on=["t1"]),
            TaskSpec(task_id="t3", description="task 3", agent_slug="primary", depends_on=["t2"]),
        ]
        plan = TaskPlan(tasks=tasks, synthesis_task_id="t3", reasoning="topo")
        order = plan.topo_order()
        assert order.index("t1") < order.index("t2") < order.index("t3")

    def test_executable_tasks(self):
        tasks = [
            TaskSpec(task_id="t1", description="task 1", agent_slug="primary"),
            TaskSpec(task_id="t2", description="task 2", agent_slug="primary", depends_on=["t1"]),
        ]
        plan = TaskPlan(tasks=tasks, synthesis_task_id="t2", reasoning="exec")
        assert [t.task_id for t in plan.executable_tasks(set())] == ["t1"]
        assert [t.task_id for t in plan.executable_tasks({"t1"})] == ["t2"]
        assert plan.executable_tasks({"t1", "t2"}) == []

    def test_get_task(self):
        tasks = self._make_tasks(2)
        plan = TaskPlan(tasks=tasks, synthesis_task_id="t2", reasoning="get")
        assert plan.get_task("t1") is not None
        assert plan.get_task("t1").task_id == "t1"
        assert plan.get_task("t99") is None

    def test_tasks_min_length(self):
        with pytest.raises(ValidationError):
            TaskPlan(tasks=[], synthesis_task_id="t1", reasoning="empty")

    def test_tasks_max_length(self):
        tasks = self._make_tasks(21)
        with pytest.raises(ValidationError):
            TaskPlan(tasks=tasks, synthesis_task_id="t21", reasoning="too many")