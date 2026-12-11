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


class TestGateReportToEvalReport:
    """run_experiment 门禁报告 -> 回归对比 EvalReport 形状的派生转换。"""

    def _gate_report(self, *, decision="PASS", l1_avg=1.0, l2_avg=0.8, l3_avg=0.9):
        return {
            "generated_at": 1234567890.0,
            "decision": decision,
            "l1": {"avg": l1_avg, "fail_count": 0, "total": 10},
            "layers": {
                "l2": {"avg": l2_avg, "fail_count": 1, "total": 10},
                "l3": {"avg": l3_avg, "fail_count": 0, "total": 10},
            },
            "failures": [{"sample_id": "s1"}],
        }

    def test_weighted_total_uses_layer_weights(self):
        from eval.report import gate_report_to_eval_report

        out = gate_report_to_eval_report(self._gate_report())
        assert out["total_score"] == pytest.approx(0.3 * 1.0 + 0.4 * 0.8 + 0.3 * 0.9)
        assert out["level_scores"] == {"l1": 1.0, "l2": 0.8, "l3": 0.9}
        assert out["overall_pass"] is True

    def test_block_decision_maps_to_fail(self):
        from eval.report import gate_report_to_eval_report

        out = gate_report_to_eval_report(self._gate_report(decision="BLOCK"))
        assert out["overall_pass"] is False

    def test_counts_and_sample_count_derived(self):
        from eval.report import gate_report_to_eval_report

        out = gate_report_to_eval_report(self._gate_report())
        assert out["counts"]["l2"] == {"passed": 9, "failed": 1, "skipped": 0}
        assert out["sample_count"] == {"l1": 10, "l2": 10, "l3": 10}
        assert out["failures"] == [{"sample_id": "s1"}]

    def test_dimensions_empty_a1_locally(self):
        from eval.report import gate_report_to_eval_report

        out = gate_report_to_eval_report(self._gate_report())
        assert out["dimensions"] == []

    def test_l1_only_run_missing_layers_no_crash(self):
        from eval.report import gate_report_to_eval_report

        gate = {"generated_at": 1.0, "decision": "PASS",
                "l1": {"avg": 0.95, "fail_count": 0, "total": 5}, "layers": {}}
        out = gate_report_to_eval_report(gate)
        assert out["level_scores"] == {"l1": 0.95, "l2": 0.0, "l3": 0.0}
        assert out["total_score"] == pytest.approx(0.3 * 0.95)

    def test_derived_candidate_consumable_by_compare_reports(self):
        from eval.report import gate_report_to_eval_report

        base = gate_report_to_eval_report(self._gate_report(l2_avg=0.9))
        cand = gate_report_to_eval_report(self._gate_report(l2_avg=0.7))
        r = compare_reports(base, cand, total_threshold=0.03)
        assert r.has_regression is True
        assert any("total score regressed" in x for x in r.reasons)

        same = compare_reports(base, gate_report_to_eval_report(self._gate_report(l2_avg=0.9)))
        assert same.has_regression is False