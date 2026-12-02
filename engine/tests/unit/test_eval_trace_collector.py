from __future__ import annotations

from unittest.mock import patch

from agentportcore.engine.infrastructure.observability.eval_trace_collector import (
    build_adapter_raw,
    check_trace_completeness,
)
from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.infrastructure.observability.otel_tracer import (
    RunTraceContext,
    tracer,
)


def _span(layer: str, **attrs):
    return {"attributes": {"phase": layer, **attrs}}


def _timed_span(layer: str, start: float, end: float, **attrs):
    return {
        "attributes": {"phase": layer, **attrs},
        "start_time": start,
        "end_time": end,
        "duration_ms": (end - start) * 1000,
        "parent_span_id": None,
    }


class TestCheckTraceCompleteness:
    def test_complete_trace_zero_missing(self):
        spans = [
            _span("run", run_id="r1", complexity_level="l3", user_id="u1", session_id="s1"),
            _span("supervisor", iteration=1, decision="continue", replan_count=0),
        ]
        result = check_trace_completeness(spans)
        assert result["missing_critical_spans"] == 0
        assert result["missing_required_attrs"] == 0

    def test_plain_run_root_with_phase_is_not_misreported(self):
        spans = [_span("run")]
        result = check_trace_completeness(spans)
        assert result["missing_critical_spans"] == 0
        assert result["missing_required_attrs"] == 0
        assert result["missing_optional_attrs"] == 0

    def test_missing_run_root_counts_critical(self):
        spans = [_span("supervisor")]
        assert check_trace_completeness(spans)["missing_critical_spans"] == 1

    def test_non_six_layer_span_without_phase_not_counted_as_missing(self):
        # 无 phase 的追踪 span（如 security_gate / embeddings / llm_gateway）不属于
        # 六层完备性契约，不计入缺失；仅 run 根 span 缺失时记 critical。
        spans = [{"attributes": {"run_id": "r1"}}]
        result = check_trace_completeness(spans)
        assert result["missing_required_attrs"] == 0
        assert result["missing_optional_attrs"] == 0
        assert result["missing_critical_spans"] == 1

    def test_mixed_trace_with_non_six_layer_spans_not_misreported(self):
        # 真实 run 的 trace 会混入无 phase 的追踪 span，仍应判完备（不降级）。
        spans = [
            _span("run", run_id="r1", complexity_level="l2"),
            _span("supervisor", iteration=1, decision="continue", replan_count=0),
            {"attributes": {"uid": "u1", "project_id": "p1"}},  # security_gate, 无 phase
            {"attributes": {"model": "gpt-4o"}},  # llm_gateway, 无 phase
            {"attributes": {}},  # embeddings, 无 phase
        ]
        result = check_trace_completeness(spans)
        assert result["missing_critical_spans"] == 0
        assert result["missing_required_attrs"] == 0
        assert result["missing_optional_attrs"] == 0

    def test_unknown_phase_span_not_counted_as_missing(self):
        spans = [
            _span("run"),
            {"attributes": {"phase": "some_other_layer", "foo": "bar"}},
        ]
        result = check_trace_completeness(spans)
        assert result["missing_required_attrs"] == 0
        assert result["missing_optional_attrs"] == 0

    def test_run_layer_not_checked_for_optional(self):
        spans = [_span("run")]
        assert check_trace_completeness(spans)["missing_optional_attrs"] == 0

    def test_missing_optional_attrs_counted_for_supervisor(self):
        spans = [_span("supervisor")]
        assert check_trace_completeness(spans)["missing_optional_attrs"] == 3

    def test_empty_spans(self):
        result = check_trace_completeness([])
        assert result["missing_critical_spans"] == 1
        assert result["missing_required_attrs"] == 0
        assert result["missing_optional_attrs"] == 0


class TestBuildAdapterRaw:
    def test_nonexistent_run_returns_empty(self):
        assert build_adapter_raw("nonexistent_run_xyz_123") == {}

    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.tracer"
    )
    def test_tracer_error_is_swallowed(self, mock_tracer):
        mock_tracer.get_trace_spans.side_effect = RuntimeError("boom")
        assert build_adapter_raw("r1") == {}

    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.tracer"
    )
    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.metrics"
    )
    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.token_governor"
    )
    def test_auditability_collected_when_spans_present(
        self, mock_governor, mock_metrics, mock_tracer
    ):
        mock_tracer.get_trace_spans.return_value = [
            _span("run", run_id="r1", complexity_level="l3", user_id="u", session_id="s")
        ]
        mock_metrics.run_stats.return_value = {}
        mock_governor.get_budget.return_value = None
        raw = build_adapter_raw("r1")
        assert "auditability" in raw
        assert raw["auditability"]["missing_critical_spans"] == 0

    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.tracer"
    )
    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.metrics"
    )
    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.token_governor"
    )
    def test_latency_from_trace_duration_without_end_run(
        self, mock_governor, mock_metrics, mock_tracer
    ):
        mock_tracer.get_trace_spans.return_value = [_timed_span("run", 1000.0, 1001.5)]
        mock_metrics.run_stats.return_value = {}
        mock_governor.get_budget.return_value = None
        raw = build_adapter_raw("r1")
        assert "latency" in raw
        assert abs(raw["latency"]["p95"] - 1500.0) < 1e-6
        assert raw["latency"]["threshold_ms"] > 0

    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.tracer"
    )
    @patch(
        "agentportcore.engine.infrastructure.observability.eval_trace_collector.metrics"
    )
    def test_token_cost_prefers_real_usage_over_governor(self, mock_metrics, mock_tracer):
        mock_tracer.get_trace_spans.return_value = [_span("run")]
        mock_metrics.run_stats.return_value = {
            "tokens": {"input_tokens": 120, "output_tokens": 80}
        }
        raw = build_adapter_raw("r1")
        assert raw["token_cost"]["tokens_used"] == 200


class TestRecordTokenUsageBackfill:
    def test_run_id_backfills_run_level_tokens(self):
        rid = "test_backfill_rid_001"
        try:
            metrics.record_token_usage(
                {"input_tokens": 10, "output_tokens": 5, "calls": 1}, run_id=rid
            )
            stats = metrics.run_stats(rid)
            assert stats["tokens"]["input_tokens"] == 10
            assert stats["tokens"]["output_tokens"] == 5
            metrics.record_token_usage(
                {"input_tokens": 3, "output_tokens": 2, "calls": 1}, run_id=rid
            )
            stats = metrics.run_stats(rid)
            assert stats["tokens"]["input_tokens"] == 13
            assert stats["tokens"]["output_tokens"] == 7
        finally:
            metrics._run_metrics.pop(rid, None)


class TestRunTraceContextPhase:
    async def test_run_root_span_sets_phase_run(self):
        rid = "test_phase_run_xyz_777"
        try:
            async with RunTraceContext(run_id=rid, agent_slug="a"):
                pass
            spans = tracer.get_trace_spans(rid)
            run_spans = [
                s for s in spans if (s.get("attributes") or {}).get("phase") == "run"
            ]
            assert run_spans, "run root span with phase=run not found"
        finally:
            tracer._spans.pop(rid, None)
