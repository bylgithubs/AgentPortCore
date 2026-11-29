from __future__ import annotations

from agentportcore.evaluation import EvaluationPipeline, PipelineHooks
from agentportcore.evaluation.report import EvalReport, SampleResult


def _make_report() -> EvalReport:
    return EvalReport(
        generated_at=1.0,
        level_scores={"l1": 1.0},
        total_score=1.0,
        overall_pass=True,
        counts={"l1": {"passed": 1, "failed": 0, "skipped": 0}},
        sample_count={"l1": 1},
    )


def _make_hooks(**overrides) -> tuple[PipelineHooks, dict]:
    calls: dict = {
        "scorers": [],
        "build_report": None,
        "write": [],
        "snapshot": [],
        "summary": 0,
        "drift": 0,
    }

    def scorer_l1():
        calls["scorers"].append("l1")
        return [SampleResult("s1", "l1", 1.0, True, "passed")]

    def scorer_l2():
        calls["scorers"].append("l2")
        return [SampleResult("s2", "l2", 0.9, True, "passed")]

    def scorer_l3():
        calls["scorers"].append("l3")
        return [SampleResult("s3", "l3", 1.0, True, "passed")]

    def build_report(level_results):
        calls["build_report"] = dict(level_results)
        return _make_report()

    def write_report(report, report_path):
        calls["write"].append(report_path)
        return "/tmp/out.json"

    def save_snapshot(report):
        calls["snapshot"].append(1)
        return "/tmp/snap.json"

    def print_summary(report):
        calls["summary"] += 1

    def drift_check():
        calls["drift"] += 1
        return {}

    hooks = PipelineHooks(
        scorers={"l1": scorer_l1, "l2": scorer_l2, "l3": scorer_l3},
        build_report=build_report,
        collect_dimensions=lambda: [],
        write_report=write_report,
        save_snapshot=save_snapshot,
        is_full_run=lambda levels: set(levels) >= {"l1", "l2", "l3"},
        print_summary=print_summary,
        drift_check=drift_check,
    )
    for key, value in overrides.items():
        setattr(hooks, key, value)
    return hooks, calls


class TestEvaluationPipeline:
    def test_dispatches_only_requested_levels(self):
        hooks, calls = _make_hooks()
        EvaluationPipeline(hooks).run(["l1", "l3"])
        assert calls["scorers"] == ["l1", "l3"]

    def test_build_report_receives_level_results(self):
        hooks, calls = _make_hooks()
        EvaluationPipeline(hooks).run(["l2"])
        assert calls["build_report"] is not None
        assert list(calls["build_report"].keys()) == ["l2"]
        assert calls["build_report"]["l2"][0].sample_id == "s2"

    def test_collect_dimensions_wired_to_report(self):
        marker = [object()]
        hooks, _ = _make_hooks(collect_dimensions=lambda: marker)
        report = EvaluationPipeline(hooks).run(["l1"])
        assert report.dimensions is marker

    def test_full_run_triggers_snapshot(self):
        hooks, calls = _make_hooks()
        EvaluationPipeline(hooks).run(["l1", "l2", "l3"])
        assert calls["snapshot"] == [1]

    def test_partial_run_skips_snapshot(self):
        hooks, calls = _make_hooks()
        EvaluationPipeline(hooks).run(["l1"])
        assert calls["snapshot"] == []

    def test_report_path_passthrough_and_skips_snapshot(self):
        hooks, calls = _make_hooks()
        EvaluationPipeline(hooks).run(["l1", "l2", "l3"], report_path="/custom/path.json")
        assert calls["write"] == ["/custom/path.json"]
        assert calls["snapshot"] == []

    def test_drift_exception_does_not_abort(self):
        def boom():
            raise RuntimeError("drift service down")

        hooks, _ = _make_hooks(drift_check=boom)
        report = EvaluationPipeline(hooks).run(["l1", "l2", "l3"])
        assert report is not None
        assert report.overall_pass is True

    def test_unknown_level_ignored_without_error(self):
        hooks, calls = _make_hooks()
        EvaluationPipeline(hooks).run(["l1", "l9"])
        assert calls["scorers"] == ["l1"]