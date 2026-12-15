from __future__ import annotations

from agentportcore.engine.domain.value_objects.step import StepType
from agentportcore.engine.infrastructure.observability.metrics_prometheus import metrics_adapter
from agentportcore.engine.infrastructure.observability.step_span_bridge import step_span_bridge


class TestMetricsPrometheusAdapter:
    def test_render_prometheus_basic(self):
        snapshot = {
            "counters": {"agentportcore_run_count": 42, "agentportcore_tool_calls[tool=shell]": 10},
            "gauges": {"agentportcore_active_runs": 5},
            "histograms": {
                "agentportcore_run_latency": {
                    "count": 100,
                    "sum": 5000.0,
                    "avg": 50.0,
                    "p50": 45.0,
                    "p95": 90.0,
                    "p99": 150.0,
                }
            },
            "system": {
                "total_token_usage": 12345,
                "estimated_cost_usd": 0.42,
                "tracked_runs": 100,
            },
        }
        text = metrics_adapter.render_prometheus(snapshot)
        # counter：单前缀 + 强制 _total 后缀（Prometheus 规范），不得重复加前缀
        assert "# TYPE agentportcore_run_count_total counter" in text
        assert "agentportcore_run_count_total 42" in text
        assert 'agentportcore_tool_calls_total{tool="shell"} 10' in text
        assert "agentportcore_agentportcore_run_count" not in text
        # gauge：单前缀，不得重复加前缀
        assert "# TYPE agentportcore_active_runs gauge" in text
        assert "agentportcore_active_runs 5" in text
        assert "agentportcore_agentportcore_active_runs" not in text
        # histogram：标准 _bucket/_sum/_count 格式（兼容 histogram_quantile）
        assert "# TYPE agentportcore_run_latency histogram" in text
        assert 'agentportcore_run_latency_bucket{le="+Inf"} 100' in text
        assert "agentportcore_run_latency_sum 5000" in text
        assert "agentportcore_run_latency_count 100" in text
        # system：token 走专属映射名，其余数值为 gauge
        assert "agentportcore_token_usage_total_tokens 12345" in text
        assert "agentportcore_system_tracked_runs 100" in text

    def test_render_prometheus_empty(self):
        text = metrics_adapter.render_prometheus({"counters": {}, "gauges": {}, "histograms": {}, "system": {}})
        assert text.endswith("\n")

    def test_sanitize(self):
        assert metrics_adapter._sanitize("run_count") == "agentportcore_run_count"
        assert metrics_adapter._sanitize("tool_calls[tool=shell,run=r1]") == "agentportcore_tool_calls_tool_shell_run_r1"


class TestStepSpanBridge:
    def test_snapshot(self):
        snap = step_span_bridge.snapshot()
        assert "enabled" in snap
        assert "active_spans" in snap
        assert "mode" in snap

    def test_step_type_to_span_name(self):
        name1 = step_span_bridge.step_type_to_span_name(StepType.TOOL_START)
        assert "tool_start" in name1
        name2 = step_span_bridge.step_type_to_span_name(StepType.TOOL_START, agent_id="MyAgent")
        assert "MyAgent" in name2

    def test_end_step_span_no_crash_when_span_missing(self):
        step_span_bridge.end_step_span("nonexistent_step", success=True)

    def test_disabled_returns_none(self, monkeypatch):
        monkeypatch.setattr(step_span_bridge, "_enabled", False)
        result = step_span_bridge.start_step_span(
            "step_disabled",
            run_id="run_disabled",
            step_type=StepType.RUN_COMPLETED,
        )
        assert result is None