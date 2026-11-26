from agentportcore.evaluation.metrics.capacity import (
    CapacityStats,
    CapacityThresholds,
    evaluate_capacity,
    parse_locust_stats_row,
)


def _stats(**kw) -> CapacityStats:
    base = dict(requests=100, failures=0, avg_ms=10.0, p50_ms=8.0, p95_ms=50.0, p99_ms=90.0, rps=200.0)
    base.update(kw)
    return CapacityStats(**base)


class TestParseLocustStatsRow:
    def test_maps_aggregated_columns(self):
        row = {
            "Type": "Aggregated",
            "Name": "",
            "Request Count": "100",
            "Failure Count": "2",
            "Average Response Time": "12.3",
            "50%": "9",
            "95%": "55.5",
            "99%": "99",
            "Requests/s": "200.5",
        }
        s = parse_locust_stats_row(row)
        assert s.requests == 100
        assert s.failures == 2
        assert s.avg_ms == 12.3
        assert s.p50_ms == 9.0
        assert s.p95_ms == 55.5
        assert s.p99_ms == 99.0
        assert abs(s.rps - 200.5) < 1e-6

    def test_missing_fields_default_safely(self):
        s = parse_locust_stats_row({"Type": "Aggregated"})
        assert s.requests == 0
        assert s.failures == 0
        assert s.p95_ms is None
        assert s.rps == 0.0

    def test_real_locust247_aggregated_row_shape(self):
        row = {
            "Type": "",
            "Name": "Aggregated",
            "Request Count": "371",
            "Failure Count": "0",
            "Median Response Time": "2",
            "Average Response Time": "2.446",
            "Min Response Time": "0.7",
            "Max Response Time": "6.6",
            "Average Content Size": "2.0",
            "Requests/s": "37.96",
            "Failures/s": "0.0",
            "50%": "2",
            "66%": "3",
            "75%": "3",
            "80%": "3",
            "90%": "4",
            "95%": "5",
            "98%": "5",
            "99%": "6",
            "99.9%": "7",
            "99.99%": "7",
            "100%": "7",
        }
        s = parse_locust_stats_row(row)
        assert s.requests == 371
        assert s.failures == 0
        assert abs(s.rps - 37.96) < 1e-6
        assert s.p50_ms == 2.0
        assert s.p95_ms == 5.0
        assert s.p99_ms == 6.0
        assert abs(s.avg_ms - 2.446) < 1e-3


class TestEvaluateCapacity:
    def test_passes_within_thresholds(self):
        r = evaluate_capacity(_stats())
        assert r.passed is True
        assert r.skipped is False
        assert r.blocking is False
        assert r.breaches == []

    def test_breach_on_p95(self):
        r = evaluate_capacity(_stats(p95_ms=1500.0), CapacityThresholds(p95_max_ms=1000.0))
        assert r.passed is False
        assert any("p95" in b for b in r.breaches)
        assert r.blocking is False

    def test_breach_on_failure_rate(self):
        r = evaluate_capacity(_stats(failures=5), CapacityThresholds(failure_rate_max=0.01))
        assert r.passed is False
        assert any("failure_rate" in b for b in r.breaches)
        assert r.stats["failure_rate"] == 0.05

    def test_skip_when_insufficient_requests(self):
        r = evaluate_capacity(_stats(requests=0), block_on_breach=True)
        assert r.skipped is True
        assert r.passed is False
        assert r.blocking is False
        assert "insufficient" in r.reason

    def test_block_on_breach_only_blocks_real_breach(self):
        blocked = evaluate_capacity(_stats(p95_ms=2000.0), block_on_breach=True)
        assert blocked.blocking is True
        skipped = evaluate_capacity(_stats(requests=0), block_on_breach=True)
        assert skipped.blocking is False

    def test_accepts_dict_inputs(self):
        r = evaluate_capacity(
            {"requests": 50, "failures": 0, "p95_ms": 100.0, "rps": 10.0},
            {"p95_max_ms": 200.0, "failure_rate_max": 0.01, "min_requests": 1},
        )
        assert r.passed is True
        assert r.thresholds["p95_max_ms"] == 200.0

    def test_to_dict_serializable(self):
        r = evaluate_capacity(_stats())
        d = r.to_dict()
        assert d["passed"] is True
        assert isinstance(d["stats"], dict)
