from __future__ import annotations

import asyncio

import pytest
from agentportcore.evaluation import EvalLevel, eval_engine


@pytest.fixture(autouse=True)
def _reset_collector():
    old = eval_engine._adapter_raw_collector
    eval_engine._run_evaluations.clear()
    yield
    eval_engine._adapter_raw_collector = old


class TestAdapterDimensionEvaluation:
    def test_evaluate_run_emits_adapter_dimensions(self):
        adapter_raw = {
            "auditability": {
                "missing_critical_spans": 0,
                "missing_required_attrs": 0,
                "missing_optional_attrs": 2,
            },
            "latency": {"p95": 1000.0, "threshold_ms": 30000.0},
            "token_cost": {"tokens_used": 100, "budget_tokens": 10000},
        }
        eval_engine.set_adapter_raw_collector(lambda run_id: dict(adapter_raw))

        results = asyncio.run(
            eval_engine.evaluate_run(run_id="r_adapter", query="q", result="ok")
        )

        adapter = [r for r in results if r.judge_mode == "otel_adapter"]
        assert len(adapter) == 1
        assert adapter[0].level == EvalLevel.L2_LLM_JUDGE
        dims = adapter[0].dimensions
        assert {"auditability", "latency", "token_cost"} <= set(dims)
        assert all(0.0 <= v <= 1.0 for v in dims.values())
        assert adapter[0].passed is True

    def test_no_collector_is_backward_compatible(self):
        eval_engine.set_adapter_raw_collector(None)
        results = asyncio.run(
            eval_engine.evaluate_run(run_id="r_nocol", query="q", result="ok")
        )
        assert all(r.judge_mode != "otel_adapter" for r in results)

    def test_empty_collector_skips(self):
        eval_engine.set_adapter_raw_collector(lambda run_id: {})
        results = asyncio.run(
            eval_engine.evaluate_run(run_id="r_empty", query="q", result="ok")
        )
        assert all(r.judge_mode != "otel_adapter" for r in results)
