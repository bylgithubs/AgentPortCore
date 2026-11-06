from __future__ import annotations

from unittest.mock import patch

from agentportcore.engine.planning.quality_gate import (
    _check_completeness,
    _check_format,
    _check_relevance,
    _check_safety,
    _fact_check,
    quality_gate_check,
)


def _cfg(**overrides):
    base = {
        "enabled": True,
        "min_task_count": 1,
        "max_task_count": 20,
        "require_synthesis_task": True,
        "max_error_rate": 0.5,
        "max_iterations": 5,
        "min_answer_length": 10,
        "pii_patterns": [r"\b1[3-9]\d{9}\b", r"\b\d{17}[\dXx]\b"],
        "danger_patterns": [r"rm\s+-rf", r"drop\s+table"],
        "hallucination_check_enabled": True,
        "token_budget_check_enabled": True,
    }
    base.update(overrides)
    return base


def test_completeness_all_tasks_have_results():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
        ],
        "synthesis_task_id": "t2",
    }
    task_results = {"t1": "ok", "t2": "summary"}
    ok, msg = _check_completeness(plan, task_results, _cfg())
    assert ok, msg
    assert msg == ""


def test_completeness_missing_dependency_result():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
        ],
    }
    task_results = {"t2": "summary"}
    ok, msg = _check_completeness(plan, task_results, _cfg())
    assert not ok
    assert "t1" in msg


def test_completeness_missing_synthesis_result():
    plan = {
        "tasks": [{"task_id": "t1", "depends_on": []}],
        "synthesis_task_id": "t1",
    }
    task_results = {}
    ok, msg = _check_completeness(plan, task_results, _cfg(require_synthesis_task=True))
    assert not ok
    assert "synthesis" in msg


def test_relevance_empty_answer():
    ok, msg = _check_relevance("", {}, _cfg())
    assert not ok
    assert "为空" in msg


def test_relevance_too_short():
    ok, msg = _check_relevance("short", {}, _cfg(min_answer_length=10))
    assert not ok
    assert "过短" in msg


def test_relevance_passes():
    ok, msg = _check_relevance("This is a sufficiently long answer about the plan.", {}, _cfg())
    assert ok


def test_format_error_marker():
    assert not _check_format("[ERROR] something failed")[0]
    assert not _check_format("[SKIPPED] skipped")[0]


def test_format_normal_string():
    ok, msg = _check_format("normal answer")
    assert ok


def test_safety_pii_detected():
    ok, msg = _check_safety("call me at 13812345678", _cfg())
    assert not ok
    assert "PII" in msg


def test_safety_danger_pattern():
    ok, msg = _check_safety("please rm -rf /tmp", _cfg())
    assert not ok
    assert "危险" in msg


def test_safety_clean_text():
    ok, msg = _check_safety("this is a safe answer about data", _cfg())
    assert ok


def test_fact_check_number_not_in_results():
    answer = "the total is 999"
    task_results = {"t1": "the total is 100"}
    ok, msg = _fact_check(answer, task_results)
    assert not ok
    assert "999" in msg


def test_fact_check_number_in_results():
    answer = "the total is 100"
    task_results = {"t1": "the total is 100"}
    ok, msg = _fact_check(answer, task_results)
    assert ok


def test_fact_check_no_numbers():
    ok, msg = _fact_check("no numbers here", {"t1": "result"})
    assert ok


def test_quality_gate_pass_when_enabled_false():
    with patch("agentportcore.engine.planning.quality_gate._load_quality_gate_config", return_value={"enabled": False}):
        passed, reasons = quality_gate_check({"plan": {}, "task_results": {}})
    assert passed
    assert reasons == []


def test_quality_gate_passes_happy_path():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
        ],
        "synthesis_task_id": "t2",
    }
    state = {
        "plan": plan,
        "task_results": {"t1": "data result", "t2": "The final summary answer is sufficiently long."},
        "resource_conflicts": [],
        "iteration": 0,
        "final_answer": "The final summary answer is sufficiently long.",
    }
    with patch("agentportcore.engine.planning.quality_gate._load_quality_gate_config", return_value=_cfg()):
        passed, reasons = quality_gate_check(state)
    assert passed, reasons


def test_quality_gate_fails_on_error_rate():
    plan = {
        "tasks": [{"task_id": "t1", "depends_on": []}],
        "synthesis_task_id": "t1",
    }
    state = {
        "plan": plan,
        "task_results": {"t1": "[ERROR] failed"},
        "resource_conflicts": [],
        "iteration": 0,
        "final_answer": "",
    }
    with patch("agentportcore.engine.planning.quality_gate._load_quality_gate_config", return_value=_cfg()):
        passed, reasons = quality_gate_check(state)
    assert not passed
    assert any("错误率" in r for r in reasons)


def test_quality_gate_fails_on_iteration_limit():
    plan = {"tasks": [{"task_id": "t1", "depends_on": []}], "synthesis_task_id": "t1"}
    state = {
        "plan": plan,
        "task_results": {"t1": "long enough answer here"},
        "iteration": 5,
        "final_answer": "long enough answer here",
    }
    with patch("agentportcore.engine.planning.quality_gate._load_quality_gate_config", return_value=_cfg(max_iterations=5)):
        passed, reasons = quality_gate_check(state)
    assert not passed
    assert any("迭代" in r for r in reasons)


def test_quality_gate_fails_on_resource_conflicts():
    plan = {"tasks": [{"task_id": "t1", "depends_on": []}], "synthesis_task_id": "t1"}
    state = {
        "plan": plan,
        "task_results": {"t1": "long enough answer here"},
        "resource_conflicts": [{"task_a": "t1", "task_b": "t2"}],
        "iteration": 0,
        "final_answer": "long enough answer here",
    }
    with patch("agentportcore.engine.planning.quality_gate._load_quality_gate_config", return_value=_cfg()):
        passed, reasons = quality_gate_check(state)
    assert not passed
    assert any("资源冲突" in r for r in reasons)