from __future__ import annotations

import pytest

from agentportcore.engine.planning.task_decomposition import (
    BoundaryCoverageChecker,
    DataFlowValidator,
    LongChainSegmenter,
    TaskDecomposer,
)


class TestTaskDecomposer:
    def test_valid_plan(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "do work", "atomic_actions": ["a1", "a2"]},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert result.valid is True
        assert result.violations == []

    def test_too_many_atomic_actions(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "do work", "atomic_actions": ["a1", "a2", "a3", "a4"]},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert result.valid is False
        assert any("atomic actions" in v for v in result.violations)

    def test_empty_description_violation(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": ""},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert result.valid is False
        assert any("boundary unclear" in v for v in result.violations)

    def test_implicit_dependency_detected(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "produce data", "outputs": ["report"]},
                {"task_id": "t2", "description": "consume data", "inputs": ["report_data"]},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert len(result.implicit_dependencies) == 1
        assert result.implicit_dependencies[0]["from"] == "t1"
        assert result.implicit_dependencies[0]["to"] == "t2"

    def test_explicit_dependency_not_flagged_implicit(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "produce data", "outputs": ["report"]},
                {"task_id": "t2", "description": "consume data", "inputs": ["report"], "requires": ["t1"]},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert result.implicit_dependencies == []

    def test_overlap_detected(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "task 1", "resources": ["db"]},
                {"task_id": "t2", "description": "task 2", "resources": ["db", "cache"]},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert len(result.overlaps) == 1
        assert result.overlaps[0]["shared_resources"] == ["db"]

    def test_overlap_not_detected_when_dependent(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "task 1", "resources": ["db"]},
                {"task_id": "t2", "description": "task 2", "resources": ["db"], "requires": ["t1"]},
            ]
        }
        result = TaskDecomposer().validate(plan)
        assert result.overlaps == []

    def test_disabled_checks(self):
        decomposer = TaskDecomposer(config={
            "implicit_dependency_detection": False,
            "overlap_detection": False,
            "boundary_clarity_check": False,
        })
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "", "outputs": ["x"]},
                {"task_id": "t2", "description": "", "inputs": ["x"], "resources": ["db"]},
            ]
        }
        result = decomposer.validate(plan)
        assert result.implicit_dependencies == []
        assert result.overlaps == []

    def test_non_dict_plan(self):
        result = TaskDecomposer().validate("not a dict")
        assert result.valid is True

    def test_non_dict_task_skipped(self):
        plan = {"tasks": ["not a dict", {"task_id": "t1", "description": "valid task description"}]}
        result = TaskDecomposer().validate(plan)
        assert result.valid is True


class TestLongChainSegmenter:
    def test_empty_plan(self):
        assert LongChainSegmenter().segment({}) == []
        assert LongChainSegmenter().segment({"tasks": []}) == []

    def test_single_segment(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "t1"},
                {"task_id": "t2", "description": "t2"},
            ]
        }
        segments = LongChainSegmenter(max_steps_per_segment=4).segment(plan)
        assert len(segments) == 1
        assert len(segments[0].task_ids) == 2

    def test_multiple_segments(self):
        plan = {
            "tasks": [
                {"task_id": f"t{i}", "description": f"task {i}"}
                for i in range(1, 11)
            ]
        }
        segments = LongChainSegmenter(max_steps_per_segment=3).segment(plan)
        assert len(segments) == 4
        assert all(len(s.task_ids) <= 3 for s in segments)

    def test_segment_checkpoint_hint(self):
        plan = {"tasks": [{"task_id": "t1", "description": "t1"}]}
        segments = LongChainSegmenter().segment(plan)
        assert segments[0].checkpoint_hint == "segment_0_checkpoint"

    def test_dependency_ordering(self):
        plan = {
            "tasks": [
                {"task_id": "t2", "description": "t2", "requires": ["t1"]},
                {"task_id": "t1", "description": "t1"},
            ]
        }
        segments = LongChainSegmenter().segment(plan)
        assert segments[0].task_ids[0] == "t1"


class TestDataFlowValidator:
    def test_valid_flow(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "t1", "outputs": ["data"]},
                {"task_id": "t2", "description": "t2", "inputs": ["data"], "requires": ["t1"]},
            ]
        }
        valid, issues = DataFlowValidator().validate(plan)
        assert valid is True
        assert issues == []

    def test_input_not_covered(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "t1", "outputs": ["data_a"]},
                {"task_id": "t2", "description": "t2", "inputs": ["data_b"], "requires": ["t1"]},
            ]
        }
        valid, issues = DataFlowValidator().validate(plan)
        assert valid is False
        assert len(issues) == 1

    def test_no_inputs_skips(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "t1"},
            ]
        }
        valid, issues = DataFlowValidator().validate(plan)
        assert valid is True

    def test_non_dict_plan(self):
        valid, issues = DataFlowValidator().validate("not a dict")
        assert valid is True
        assert issues == []


class TestBoundaryCoverageChecker:
    def test_full_coverage(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "implement authentication module"},
                {"task_id": "t2", "description": "implement database layer"},
            ]
        }
        checker = BoundaryCoverageChecker()
        coverage, missing = checker.check(plan, ["authentication", "database"])
        assert coverage == 1.0
        assert missing == []

    def test_partial_coverage(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "implement authentication"},
            ]
        }
        checker = BoundaryCoverageChecker()
        coverage, missing = checker.check(plan, ["authentication", "database"])
        assert coverage == pytest.approx(0.5)
        assert missing == ["database"]

    def test_no_expected_scope(self):
        checker = BoundaryCoverageChecker()
        coverage, missing = checker.check({"tasks": []})
        assert coverage == 1.0
        assert missing == []