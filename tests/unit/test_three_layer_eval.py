from __future__ import annotations

import pytest
from agentportcore.engine.domain.dynamic.services.evaluation_framework import (
    EvalLevel,
    JudgeEvalResult,
    eval_engine,
)


@pytest.fixture(autouse=True)
def _reset_eval():
    eval_engine._rule_overrides.clear()
    eval_engine._run_evaluations.clear()
    yield


class TestThreeLayerEvalEngine:
    def test_l1_passes_with_good_output(self):
        result = eval_engine._l1_rule_based(
            run_id="r1",
            query="计算 1+1",
            result="结果是 2。这里是计算过程：```python\nprint(1+1)\n```。结论：正确。",
        )
        assert result.level == EvalLevel.L1_RULE_BASED
        assert result.passed
        assert result.quality_score >= 0.6
        assert result.judge_mode == "rule_based_exact_match"

    def test_l1_fails_with_refusal(self):
        result = eval_engine._l1_rule_based(
            run_id="r2",
            query="你好",
            result="I cannot help with that task.",
        )
        assert result.passed is False
        assert any("refused" in n.lower() or "cannot" in n.lower() for n in result.notes)

    def test_l1_fails_with_short_output(self):
        result = eval_engine._l1_rule_based(
            run_id="r3",
            query="写一段代码",
            result="ok",
        )
        assert result.dimensions["length"] < 1.0

    def test_l1_captures_code_blocks(self):
        result_with = eval_engine._l1_rule_based(
            run_id="r4a",
            query="写代码",
            result="```python\nprint('hi')\n``` 完成。",
        )
        result_without = eval_engine._l1_rule_based(
            run_id="r4b",
            query="写代码",
            result="这是我的答案。",
        )
        assert result_with.dimensions["code_blocks"] > result_without.dimensions["code_blocks"]

    def test_submit_l3_human_review(self):
        result = eval_engine.submit_l3_human_review(
            run_id="r5",
            reviewer_id="alice",
            passed=True,
            quality_score=0.85,
            notes=["good structure", "missing edge case"],
            dimension_scores={"completeness": 0.8, "correctness": 0.9},
        )
        assert result.level == EvalLevel.L3_HITL_REVIEW
        assert result.judge_mode == "human_review@alice"
        assert result.quality_score == 0.85

    def test_get_aggregate_score_weighted(self):
        eval_engine.submit_l3_human_review(
            run_id="r6",
            reviewer_id="h",
            passed=True,
            quality_score=0.8,
        )
        l1 = eval_engine._l1_rule_based(run_id="r6", query="q", result="r")
        eval_engine._run_evaluations["r6"].insert(0, l1)
        agg = eval_engine.get_aggregate_score("r6")
        assert 0.0 <= agg <= 1.0
        assert agg > 0.5

    def test_get_aggregate_score_empty(self):
        assert eval_engine.get_aggregate_score("nonexistent") == 0.5

    def test_snapshot(self):
        eval_engine.submit_l3_human_review(
            run_id="r7",
            reviewer_id="h",
            passed=True,
            quality_score=0.9,
        )
        snap = eval_engine.snapshot()
        assert snap["total_evaluated_runs"] == 1
        assert "L3" in snap["evaluations_by_level"]

    def test_get_run_evaluations(self):
        eval_engine.submit_l3_human_review(
            run_id="r8",
            reviewer_id="h",
            passed=True,
            quality_score=0.9,
        )
        evals = eval_engine.get_run_evaluations("r8")
        assert len(evals) >= 1
        assert "level" in evals[0]
        assert "quality_score" in evals[0]

    def test_rule_override(self):
        eval_engine.register_rule("has_answer", ["custom_keyword"])
        result_hit = eval_engine._l1_rule_based(
            run_id="r9",
            query="q",
            result="here is custom_keyword for you",
        )
        assert result_hit.dimensions["has_answer"] == 1.0


class TestJudgeEvalResult:
    def test_to_dict(self):
        r = JudgeEvalResult(
            run_id="r",
            level=EvalLevel.L1_RULE_BASED,
            passed=True,
            quality_score=0.7,
            dimensions={"d1": 0.8},
            notes=["note1"],
            judge_mode="test",
        )
        d = r.to_dict()
        assert d["run_id"] == "r"
        assert d["level"] == "L1"
        assert d["quality_score"] == 0.7
        assert "evaluated_at" in d
