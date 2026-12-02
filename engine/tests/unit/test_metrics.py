from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from agentportcore.engine.infrastructure.observability.metrics import (
    MAX_IN_MEMORY_RUN_METRICS,
    LatencyTracker,
    MetricsCollector,
    TokenCounter,
    metrics,
)
from agentportcore.engine.infrastructure.observability.metrics_alert import (
    check_error_rate_alert,
    check_latency_alert,
    check_slo_breach_alert,
    check_token_budget_alert,
)


class TestLatencyTracker:
    def test_record_and_percentile(self):
        lt = LatencyTracker(window_size=10)
        for v in [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]:
            lt.record("api", v)
        assert lt.percentile("api", 0.5) == 60
        assert lt.percentile("api", 0.95) == 100
        assert lt.percentile("api", 0.99) == 100

    def test_percentile_empty_returns_zero(self):
        lt = LatencyTracker()
        assert lt.percentile("missing", 0.95) == 0.0

    def test_window_capped(self):
        lt = LatencyTracker(window_size=5)
        for v in range(20):
            lt.record("api", float(v))
        stats = lt.stats("api")
        assert stats["count"] == 5

    def test_stats_empty(self):
        lt = LatencyTracker()
        s = lt.stats("missing")
        assert s["count"] == 0
        assert s["p95"] == 0


class TestTokenCounter:
    def test_add(self):
        tc = TokenCounter()
        tc.add(prompt=100, completion=50, cost=0.01)
        assert tc.prompt_tokens == 100
        assert tc.completion_tokens == 50
        assert tc.total_tokens == 150
        assert tc.estimated_cost_usd == 0.01
        assert tc.calls_count == 1

    def test_reset(self):
        tc = TokenCounter()
        tc.add(prompt=100, completion=50)
        tc.reset()
        assert tc.total_tokens == 0
        assert tc.calls_count == 0


class TestMetricsCollector:
    def test_compose_key_with_labels(self):
        key = MetricsCollector._compose_key("runs_created", {"agent": "a", "status": "ok"})
        assert "agent=a" in key
        assert "status=ok" in key

    def test_incr_and_get_counter(self):
        mc = MetricsCollector()
        mc.incr("requests")
        mc.incr("requests")
        mc.incr("requests", labels={"method": "GET"})
        assert mc.get_counter("requests") == 2
        assert mc.get_counter("requests", labels={"method": "GET"}) == 1

    def test_set_gauge(self):
        mc = MetricsCollector()
        mc.set_gauge("active_runs", 42.0)
        snap = mc.snapshot()
        assert snap["gauges"]["active_runs"] == 42.0

    def test_observe_histogram(self):
        mc = MetricsCollector()
        for v in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]:
            mc.observe("latency", v)
        snap = mc.snapshot()
        h = snap["histograms"]["latency"]
        assert h["count"] == 10
        assert h["p50"] == 6
        assert h["p95"] == 10

    def test_start_and_end_run(self):
        mc = MetricsCollector()
        mc.start_run("run-1")
        with patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mc.end_run("run-1", "success")
        stats = mc.run_stats("run-1")
        assert stats["status"] == "success"
        assert "duration_ms" in stats

    def test_record_step(self):
        mc = MetricsCollector()
        mc.start_run("run-1")
        mc.record_step("run-1", token_usage=50)
        mc.record_step("run-1", token_usage=30)
        stats = mc.run_stats("run-1")
        assert stats["steps"] == 2
        assert stats["tokens"]["completion"] == 80

    def test_system_stats(self):
        mc = MetricsCollector()
        mc.token_counter.add(prompt=100, completion=50, cost=0.01)
        mc.start_run("r1")
        s = mc.system_stats()
        assert s["total_token_usage"] == 150
        assert s["total_calls"] == 1
        assert s["tracked_runs"] == 1

    def test_run_metrics_evicted_when_over_capacity(self):
        mc = MetricsCollector()
        cap = MAX_IN_MEMORY_RUN_METRICS
        for i in range(cap + 5):
            mc.start_run(f"r-{i}")
        assert len(mc._run_metrics) == cap
        assert "r-0" not in mc._run_metrics
        assert f"r-{cap + 4}" in mc._run_metrics


class TestMetricsAlert:
    def test_check_error_rate_no_alert_below_threshold(self):
        with patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            check_error_rate_alert(total=100, errors=1)
            assert not mock_alert.called

    def test_check_error_rate_alert_triggered(self):
        with patch(
            "agentportcore.engine.config.settings.get_settings"
        ) as mock_settings, patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mock_settings.return_value = MagicMock(alert_error_rate_threshold=0.05)
            check_error_rate_alert(total=100, errors=10)
            assert mock_alert.called
            kwargs = mock_alert.call_args.kwargs
            assert kwargs["category"].value == "error_rate"

    def test_check_error_rate_zero_total(self):
        with patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            check_error_rate_alert(total=0, errors=0)
            assert not mock_alert.called

    def test_check_latency_below_threshold(self):
        with patch(
            "agentportcore.engine.config.settings.get_settings"
        ) as mock_settings, patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mock_settings.return_value = MagicMock(alert_latency_p95_threshold_ms=5000)
            check_latency_alert("api", latency_ms=100)
            assert not mock_alert.called

    def test_check_latency_above_threshold(self):
        with patch(
            "agentportcore.engine.config.settings.get_settings"
        ) as mock_settings, patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mock_settings.return_value = MagicMock(alert_latency_p95_threshold_ms=5000)
            check_latency_alert("api", latency_ms=6000)
            assert mock_alert.called

    def test_check_token_budget_below_threshold(self):
        with patch(
            "agentportcore.engine.config.settings.get_settings"
        ) as mock_settings, patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mock_settings.return_value = MagicMock(alert_token_budget_alert_pct=80)
            check_token_budget_alert(used=50, limit=1000, run_id="r1")
            assert not mock_alert.called

    def test_check_token_budget_above_threshold_warning(self):
        with patch(
            "agentportcore.engine.config.settings.get_settings"
        ) as mock_settings, patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mock_settings.return_value = MagicMock(alert_token_budget_alert_pct=80)
            check_token_budget_alert(used=850, limit=1000, run_id="r1")
            assert mock_alert.called
            kwargs = mock_alert.call_args.kwargs
            assert kwargs["severity"].value == "warning"

    def test_check_token_budget_critical_above_95(self):
        with patch(
            "agentportcore.engine.config.settings.get_settings"
        ) as mock_settings, patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            mock_settings.return_value = MagicMock(alert_token_budget_alert_pct=80)
            check_token_budget_alert(used=960, limit=1000, run_id="r1")
            kwargs = mock_alert.call_args.kwargs
            assert kwargs["severity"].value == "critical"

    def test_check_token_budget_zero_limit(self):
        with patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            check_token_budget_alert(used=100, limit=0)
            assert not mock_alert.called

    def test_check_slo_breach_below_threshold(self):
        with patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            check_slo_breach_alert("l1_success_rate", value=0.98, threshold=0.99, run_id="r1")
            assert mock_alert.called
            kwargs = mock_alert.call_args.kwargs
            assert kwargs["category"].value == "slo_breach"

    def test_check_slo_breach_above_threshold_no_alert(self):
        with patch(
            "agentportcore.engine.infrastructure.observability.metrics_alert.fire_and_forget_alert"
        ) as mock_alert:
            check_slo_breach_alert("l1_success_rate", value=0.995, threshold=0.99)
            assert not mock_alert.called


class TestMetricsPrometheusAdapter:
    def test_render_prometheus_counters(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        text = adapter.render_prometheus({"counters": {"requests": 5}})
        assert "# TYPE agentportcore_requests_total counter" in text
        assert "agentportcore_requests_total 5" in text

    def test_render_prometheus_gauges(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        text = adapter.render_prometheus({"gauges": {"active_runs": 3.0}})
        assert "# TYPE agentportcore_active_runs gauge" in text
        assert "agentportcore_active_runs 3" in text

    def test_counter_name_not_double_prefixed(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        text = adapter.render_prometheus({"counters": {"agentportcore_run_result": 1}})
        assert "agentportcore_agentportcore_run_result" not in text
        assert "agentportcore_run_result_total 1" in text

    def test_render_prometheus_histograms(self):
        from agentportcore.engine.infrastructure.observability.metrics import MetricsCollector
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        mc = MetricsCollector()
        for v in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]:
            mc.observe("latency", v)
        text = adapter.render_prometheus(mc.snapshot(), collector=mc)
        assert "# TYPE agentportcore_latency histogram" in text
        assert 'agentportcore_latency_bucket{le="+Inf"} 10' in text
        assert "agentportcore_latency_count 10" in text
        assert "agentportcore_latency_sum 55" in text

    def test_render_prometheus_system_stats(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        text = adapter.render_prometheus({"system": {"total_token_usage": 150}})
        assert "# TYPE agentportcore_token_usage_total_tokens counter" in text
        assert "agentportcore_token_usage_total_tokens 150" in text

    def test_counter_labels_are_preserved(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        text = adapter.render_prometheus(
            {"counters": {"http_requests_total[method=GET,path=/health]": 3}}
        )
        assert "# TYPE agentportcore_http_requests_total counter" in text
        assert 'agentportcore_http_requests_total{method="GET",path="/health"} 3' in text

    def test_render_json(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        text = adapter.render_json({"counters": {"x": 1}})
        import json

        assert json.loads(text)["counters"]["x"] == 1

    def test_enable_prometheus_when_not_installed(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        with patch.dict("sys.modules", {"prometheus_client": None}):
            result = adapter.enable_prometheus()
            assert result is False

    def test_enable_otel_metrics_when_not_installed(self):
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import (
            MetricsPrometheusAdapter,
        )

        adapter = MetricsPrometheusAdapter()
        with patch.dict("sys.modules", {"opentelemetry": None}):
            result = adapter.enable_otel_metrics()
            assert result is False
