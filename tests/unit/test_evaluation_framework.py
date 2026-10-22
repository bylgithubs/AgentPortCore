from __future__ import annotations

import pytest
from agentportcore.engine.domain.dynamic.services.evaluation_framework import (
    EvaluationLevel,
    EvaluationResult,
    EvaluationStatus,
    EvaluationSuite,
    HumanReviewQueue,
)


class TestL1RuleEvaluation:
    def test_pass(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l1_rule("r1", "output must contain answer", lambda o: 1.0 if "answer" in str(o) else 0.0)
        results = suite.evaluate_l1({"answer": "42"})
        assert len(results) == 1
        assert results[0].status == EvaluationStatus.PASSED
        assert results[0].score == 1.0

    def test_fail(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l1_rule("r1", "answer check", lambda o: 1.0 if "answer" in str(o) else 0.0)
        results = suite.evaluate_l1({"msg": "no solution found here"})
        assert results[0].status == EvaluationStatus.FAILED

    def test_exception_in_rule(self):
        suite = EvaluationSuite(suite_id="s1", name="test")

        def boom(o):
            raise ValueError("boom")

        suite.add_l1_rule("r1", "broken", boom)
        results = suite.evaluate_l1({"x": 1})
        assert results[0].status == EvaluationStatus.FAILED
        assert "boom" in results[0].message

    def test_no_l1_criteria(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l2_llm_judge("j1", "quality")
        results = suite.evaluate_l1({"x": 1})
        assert results == []


class TestL2LLMJudgeEvaluation:
    @pytest.mark.asyncio
    async def test_skipped_without_gateway(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l2_llm_judge("j1", "quality check")
        results = await suite.evaluate_l2({"text": "hello"}, llm_gateway=None)
        assert len(results) == 1
        assert results[0].status == EvaluationStatus.SKIPPED

    @pytest.mark.asyncio
    async def test_no_criteria(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        results = await suite.evaluate_l2({"x": 1})
        assert results == []

    @pytest.mark.asyncio
    async def test_concurrent_judges(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l2_llm_judge("j1", "quality", threshold=0.7)
        suite.add_l2_llm_judge("j2", "accuracy", threshold=0.8)

        class FakeResp:
            def __init__(self, content):
                self.content = content

        class FakeGateway:
            async def chat(self, model=None, messages=None):
                return FakeResp('{"score": 0.85, "reason": "good"}')

        results = await suite.evaluate_l2({"text": "test"}, llm_gateway=FakeGateway())
        assert len(results) == 2
        assert all(r.status == EvaluationStatus.PASSED for r in results)
        assert all(r.score == 0.85 for r in results)

    @pytest.mark.asyncio
    async def test_llm_parse_error(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l2_llm_judge("j1", "quality")

        class FakeResp:
            def __init__(self, content):
                self.content = content

        class FakeGateway:
            async def chat(self, model=None, messages=None):
                return FakeResp("not json")

        results = await suite.evaluate_l2({"x": 1}, llm_gateway=FakeGateway())
        assert results[0].status == EvaluationStatus.FAILED
        assert results[0].score == 0.0

    @pytest.mark.asyncio
    async def test_score_clamped(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l2_llm_judge("j1", "quality")

        class FakeResp:
            def __init__(self, content):
                self.content = content

        class FakeGateway:
            async def chat(self, model=None, messages=None):
                return FakeResp('{"score": 1.5, "reason": ""}')

        results = await suite.evaluate_l2({"x": 1}, llm_gateway=FakeGateway())
        assert results[0].score == 1.0


class TestAggregateAndOverallPass:
    def test_aggregate_mixed(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        results = [
            EvaluationResult("a", EvaluationLevel.L1_RULE, 1.0, EvaluationStatus.PASSED),
            EvaluationResult("b", EvaluationLevel.L1_RULE, 0.5, EvaluationStatus.FAILED),
        ]
        assert suite.aggregate(results) == 0.75

    def test_aggregate_no_passed_or_failed(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        results = [
            EvaluationResult("a", EvaluationLevel.L2_LLM_JUDGE, 0.0, EvaluationStatus.SKIPPED),
        ]
        assert suite.aggregate(results) == 0.0

    def test_overall_pass(self):
        suite = EvaluationSuite(suite_id="s1", name="test", overall_threshold=0.7)
        results = [
            EvaluationResult("a", EvaluationLevel.L1_RULE, 1.0, EvaluationStatus.PASSED),
            EvaluationResult("b", EvaluationLevel.L1_RULE, 0.5, EvaluationStatus.FAILED),
        ]
        assert suite.is_overall_pass(results) is True  # 0.75 >= 0.7

    def test_overall_fail(self):
        suite = EvaluationSuite(suite_id="s1", name="test", overall_threshold=0.9)
        results = [
            EvaluationResult("a", EvaluationLevel.L1_RULE, 1.0, EvaluationStatus.PASSED),
            EvaluationResult("b", EvaluationLevel.L1_RULE, 0.5, EvaluationStatus.FAILED),
        ]
        assert suite.is_overall_pass(results) is False  # 0.75 < 0.9

    def test_pending_l3(self):
        suite = EvaluationSuite(suite_id="s1", name="test")
        suite.add_l3_human("h1", "manual review")
        suite.add_l2_llm_judge("j1", "auto")
        assert len(suite.pending_l3()) == 1
        assert suite.pending_l3()[0].criterion_id == "h1"


class TestHumanReviewQueue:
    def test_submit(self):
        q = HumanReviewQueue()
        ticket = q.submit("run1", "s1", "h1", "description", {"out": "test"})
        assert ticket.ticket_id
        assert ticket.status == "pending"
        assert not ticket.is_resolved

    def test_list_pending(self):
        q = HumanReviewQueue()
        q.submit("run1", "s1", "h1", "d1", {})
        q.submit("run2", "s1", "h2", "d2", {})
        tickets = q.list_pending()
        assert len(tickets) == 2

    def test_assign(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        assert q.assign(t.ticket_id, "reviewer_a") is True
        loaded = q.get(t.ticket_id)
        assert loaded.assigned_to == "reviewer_a"

    def test_resolve(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        assert q.resolve(t.ticket_id, 0.85, "looks good", "reviewer_a") is True
        loaded = q.get(t.ticket_id)
        assert loaded.status == "resolved"
        assert loaded.score == 0.85
        assert loaded.is_resolved

    def test_reject(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        assert q.reject(t.ticket_id, "bad quality") is True
        loaded = q.get(t.ticket_id)
        assert loaded.status == "rejected"
        assert loaded.is_resolved

    def test_resolve_nonexistent(self):
        q = HumanReviewQueue()
        assert q.resolve("nope", 1.0) is False

    def test_reject_nonexistent(self):
        q = HumanReviewQueue()
        assert q.reject("nope") is False

    def test_assign_resolved_fails(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        q.resolve(t.ticket_id, 0.9)
        assert q.assign(t.ticket_id, "someone") is False

    def test_score_clamped(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        q.resolve(t.ticket_id, 1.5)
        assert q.get(t.ticket_id).score == 1.0
        q.resolve(t.ticket_id, -0.5)
        assert q.get(t.ticket_id).score == 0.0

    def test_stats(self):
        q = HumanReviewQueue()
        q.submit("r1", "s1", "h1", "d", {})
        t2 = q.submit("r2", "s1", "h2", "d", {})
        q.resolve(t2.ticket_id, 0.9)
        assert q.stats() == {"pending": 1, "resolved": 1, "rejected": 0, "total": 2}
