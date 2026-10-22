from __future__ import annotations

from agentportcore.engine.infrastructure.audit.token_budget import CostReport, TokenBudget, TokenBudgetManager


def _fresh_tbm() -> TokenBudgetManager:
    TokenBudgetManager._instance = None
    return TokenBudgetManager()


class TestTokenBudget:
    def test_consume_within_limit(self):
        tb = TokenBudget(run_id="r1", limit=1000)
        ok = tb.consume(input_tokens=300, output_tokens=200)
        assert ok is True
        assert tb.input_tokens == 300
        assert tb.output_tokens == 200
        assert tb.used == 500
        assert tb.remaining() == 500
        assert tb.is_exhausted is False

    def test_consume_exhausts(self):
        tb = TokenBudget(run_id="r1", limit=100)
        tb.consume(input_tokens=60, output_tokens=40)
        assert tb.is_exhausted is True
        assert tb.remaining() == 0

    def test_consume_after_exhaustion_fails(self):
        tb = TokenBudget(run_id="r1", limit=100)
        tb.consume(input_tokens=50, output_tokens=50)
        ok = tb.consume(input_tokens=10, output_tokens=10)
        assert ok is False
        assert tb.used == 100

    def test_cache_hit_tracking(self):
        tb = TokenBudget(run_id="r1", limit=1000)
        tb.consume(input_tokens=100, output_tokens=50, from_cache=True)
        tb.consume(input_tokens=200, output_tokens=100, from_cache=False)
        assert tb.cache_hits == 1
        assert tb.cache_misses == 1

    def test_remaining_clamps_zero(self):
        tb = TokenBudget(run_id="r1", limit=10)
        tb.consume(input_tokens=20, output_tokens=20)
        assert tb.remaining() == 0


class TestTokenBudgetManager:
    def test_singleton(self):
        TokenBudgetManager._instance = None
        a = TokenBudgetManager()
        b = TokenBudgetManager()
        assert a is b

    def test_set_and_get_budget(self):
        mgr = _fresh_tbm()
        budget = mgr.set_budget("run-1", 50000)
        assert budget.run_id == "run-1"
        assert budget.limit == 50000
        assert mgr.get_budget("run-1") is budget

    def test_get_missing_budget(self):
        mgr = _fresh_tbm()
        assert mgr.get_budget("unknown") is None

    def test_record_usage_creates_budget(self):
        mgr = _fresh_tbm()
        ok = mgr.record_usage("run-2", input_tokens=100, output_tokens=50, model="gpt-4o")
        assert ok is True
        budget = mgr.get_budget("run-2")
        assert budget is not None
        assert budget.input_tokens == 100
        assert budget.output_tokens == 50
        assert "gpt-4o" in budget.model_breakdown
        assert budget.model_breakdown["gpt-4o"]["input"] == 100
        assert budget.model_breakdown["gpt-4o"]["output"] == 50
        assert budget.model_breakdown["gpt-4o"]["total"] == 150

    def test_record_usage_tracks_multiple_models(self):
        mgr = _fresh_tbm()
        mgr.record_usage("run-3", 100, 50, model="gpt-4o")
        mgr.record_usage("run-3", 200, 100, model="gpt-4o-mini")
        budget = mgr.get_budget("run-3")
        assert len(budget.model_breakdown) == 2
        assert budget.input_tokens == 300
        assert budget.output_tokens == 150

    def test_get_total_usage(self):
        mgr = _fresh_tbm()
        mgr.record_usage("a", 10, 5, model="x")
        mgr.record_usage("b", 20, 8, model="y")
        total = mgr.get_total_usage()
        assert total == {"input": 30, "output": 13, "total": 43}

    def test_estimate_cost(self):
        mgr = _fresh_tbm()
        mgr.record_usage("run-cost", 1000, 500, model="gpt-4o")
        report = mgr.estimate_cost("run-cost")
        assert report.run_id == "run-cost"
        assert report.input_tokens == 1000
        assert report.output_tokens == 500
        assert report.total_tokens == 1500
        assert report.estimated_cost_usd > 0

    def test_estimate_cost_missing_run(self):
        mgr = _fresh_tbm()
        report = mgr.estimate_cost("nope")
        assert report.run_id == "nope"
        assert report.estimated_cost_usd == 0.0
        assert report.total_tokens == 0


class TestCostReport:
    def test_defaults(self):
        r = CostReport(run_id="x")
        assert r.input_tokens == 0
        assert r.output_tokens == 0
        assert r.total_tokens == 0
        assert r.estimated_cost_usd == 0.0
        assert r.model_breakdown == {}
