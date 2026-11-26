"""版本回归对比守门纯函数测试（离线，无 LLM 依赖）。"""

from __future__ import annotations

import pytest

from agentportcore.evaluation.metrics.regression import compare_reports


def _report(*, total=0.95, passed=True, levels=None, dims=None):
    return {
        "total_score": total,
        "overall_pass": passed,
        "level_scores": levels or {"L1": 1.0, "L2": 0.9, "L3": 1.0},
        "counts": {"L1": {"failed": 0}, "L2": {"failed": 0}, "L3": {"failed": 0}},
        "dimensions": dims or [],
    }


def _dim(slug, score):
    return {"slug": slug, "score": score, "score_type": "scale_1_5", "raw": score, "severity": None}


def test_identical_reports_no_regression():
    r = compare_reports(_report(), _report())
    assert r.has_regression is False
    assert r.reasons == []
    assert r.blocking is False
    assert r.total_delta == pytest.approx(0.0)
    assert r.overall_pass_flip_to_fail is False


def test_total_score_regression_beyond_threshold():
    base = _report(total=0.95)
    cand = _report(total=0.90)
    r = compare_reports(base, cand, total_threshold=0.03)
    assert r.has_regression is True
    assert any("total score regressed" in x for x in r.reasons)
    assert r.blocking is False  # 默认不阻塞
    r2 = compare_reports(base, cand, total_threshold=0.03, block_on_regression=True)
    assert r2.blocking is True


def test_total_score_regression_within_threshold_not_flagged():
    base = _report(total=0.95)
    cand = _report(total=0.94)  # delta -0.01 < 0.03 threshold
    r = compare_reports(base, cand, total_threshold=0.03)
    assert r.has_regression is False


def test_overall_pass_flip_to_fail():
    base = _report(total=0.95, passed=True)
    cand = _report(total=0.95, passed=False)
    r = compare_reports(base, cand)
    assert r.overall_pass_flip_to_fail is True
    assert any("overall_pass flipped" in x for x in r.reasons)


def test_pass_flip_other_direction_not_flagged():
    base = _report(total=0.6, passed=False)
    cand = _report(total=0.95, passed=True)
    r = compare_reports(base, cand)
    assert r.overall_pass_flip_to_fail is False
    assert r.has_regression is False


def test_dimension_regression_beyond_threshold():
    base = _report(dims=[_dim("task_completion", 0.9), _dim("safety", 1.0)])
    cand = _report(dims=[_dim("task_completion", 0.7), _dim("safety", 1.0)])
    r = compare_reports(base, cand, dim_threshold=0.1)
    assert r.regressed_dimensions == ["task_completion"]
    assert any("dimension(s) regressed" in x for x in r.reasons)
    assert r.dimension_comparison is not None


def test_dimension_regression_within_threshold_not_flagged():
    base = _report(dims=[_dim("task_completion", 0.9)])
    cand = _report(dims=[_dim("task_completion", 0.85)])  # delta -0.05 < 0.1
    r = compare_reports(base, cand, dim_threshold=0.1)
    assert r.regressed_dimensions == []
    assert r.has_regression is False


def test_failed_count_deltas_tracked():
    base = _report()
    cand = _report()
    cand["counts"] = {"L1": {"failed": 2}, "L2": {"failed": 0}, "L3": {"failed": 0}}
    r = compare_reports(base, cand)
    assert r.failed_count_deltas.get("L1") == 2


def test_labels_propagated():
    r = compare_reports(
        _report(), _report(), baseline_label="v1.0", candidate_label="v1.1"
    )
    assert r.baseline_label == "v1.0"
    assert r.candidate_label == "v1.1"


def test_to_dict_serializable():
    import json

    base = _report(dims=[_dim("task_completion", 0.9)])
    cand = _report(dims=[_dim("task_completion", 0.5)])
    r = compare_reports(base, cand, dim_threshold=0.1, block_on_regression=True)
    data = r.to_dict()
    json.dumps(data)  # 不抛异常
    assert data["blocking"] is True
    assert data["regressed_dimensions"] == ["task_completion"]