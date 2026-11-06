from __future__ import annotations

from agentportcore.engine.planning.confidence_gate import ConfidenceGate


def test_evaluate_passes_with_full_scores():
    gate = ConfidenceGate(min_confidence=0.85)
    plan = {"tasks": [{"task_id": "t1", "depends_on": []}]}
    score, passed = gate.evaluate(
        plan,
        constraint_satisfaction_rate=1.0,
        executability_score=1.0,
    )
    assert passed
    assert score == 1.0


def test_evaluate_fails_below_threshold():
    gate = ConfidenceGate(min_confidence=0.85)
    plan = {"tasks": [{"task_id": "t1", "depends_on": []}]}
    score, passed = gate.evaluate(
        plan,
        constraint_satisfaction_rate=0.5,
        executability_score=0.5,
    )
    assert not passed
    assert score < 0.85


def test_evaluate_empty_plan_zero_coverage():
    gate = ConfidenceGate()
    score, passed = gate.evaluate({"tasks": []}, constraint_satisfaction_rate=1.0, executability_score=1.0)
    assert score < 1.0


def test_should_replan_when_below_threshold_and_rounds_remaining():
    gate = ConfidenceGate(min_confidence=0.85, max_replan_rounds=2)
    need_replan, degrade = gate.should_replan(replan_rounds=0, passed=False)
    assert need_replan is True
    assert degrade is False


def test_should_not_replan_when_passed():
    gate = ConfidenceGate()
    need_replan, degrade = gate.should_replan(replan_rounds=0, passed=True)
    assert need_replan is False
    assert degrade is False


def test_degrade_to_sequential_when_max_rounds_exceeded():
    gate = ConfidenceGate(min_confidence=0.85, max_replan_rounds=2)
    need_replan, degrade = gate.should_replan(replan_rounds=2, passed=False)
    assert need_replan is False
    assert degrade is True


def test_custom_weights_applied():
    gate = ConfidenceGate(weights={"coverage": 0.5, "constraint": 0.3, "executability": 0.2})
    plan = {"tasks": [{"task_id": "t1", "depends_on": []}]}
    score, _ = gate.evaluate(
        plan,
        constraint_satisfaction_rate=0.0,
        executability_score=0.0,
    )
    assert abs(score - 0.5) < 1e-9