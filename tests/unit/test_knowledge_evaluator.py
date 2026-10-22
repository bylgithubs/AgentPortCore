from __future__ import annotations

import pytest
from agentportcore.engine.domain.ports.knowledge_base import SearchResult
from agentportcore.engine.infrastructure.knowledge.evaluations import (
    RelevanceTestCase,
    evaluate_strategy,
    run_strategy_comparison,
    summarize_reports,
)
from agentportcore.engine.infrastructure.knowledge.evaluations.llm_judge import (
    LlmJudgeResult,
    summarize_judges,
)


class _FakeKBAdapter:
    def __init__(self, results_map: dict[str, list[SearchResult]] | None = None):
        self._map = results_map or {}

    async def search(self, **kwargs):
        q = kwargs.get("query", "")
        return self._map.get(q, [])


class TestRelevanceEvaluation:
    @pytest.mark.asyncio
    async def test_empty_test_cases_returns_zero_report(self):
        adapter = _FakeKBAdapter()
        report = await evaluate_strategy(adapter, [], strategy="hybrid")
        assert report.total_queries == 0
        assert report.mrr == 0.0
        assert report.avg_latency_ms == 0.0

    @pytest.mark.asyncio
    async def test_mrr_computed_correctly(self):
        r1 = SearchResult(chunk_id="c1", content="Python basics", final_score=0.9)
        r2 = SearchResult(chunk_id="c2", content="ML intro", final_score=0.8)
        adapter = _FakeKBAdapter({"what is python": [r1, r2]})
        tc = RelevanceTestCase(
            query="what is python",
            kb_ids=["kb1"],
            expected_chunk_ids=["c1"],
        )
        report = await evaluate_strategy(adapter, [tc], strategy="hybrid")
        assert report.mrr == pytest.approx(1.0, abs=0.01)
        assert report.hits_at_k.get(1) == 1.0

    @pytest.mark.asyncio
    async def test_mrr_zero_when_no_expected_found(self):
        r2 = SearchResult(chunk_id="c2", content="ML intro", final_score=0.8)
        adapter = _FakeKBAdapter({"what is python": [r2]})
        tc = RelevanceTestCase(
            query="what is python",
            kb_ids=["kb1"],
            expected_chunk_ids=["c1"],
        )
        report = await evaluate_strategy(adapter, [tc], strategy="hybrid")
        assert report.mrr == 0.0
        assert report.hits_at_k.get(10) == 0.0

    @pytest.mark.asyncio
    async def test_strategy_comparison_runs_multiple(self):
        r = SearchResult(chunk_id="c1", content="foo", final_score=0.9)
        adapter = _FakeKBAdapter({"q1": [r]})
        tc = RelevanceTestCase(query="q1", kb_ids=["kb1"], expected_chunk_ids=["c1"])
        reports = await run_strategy_comparison(adapter, [tc], strategies=["vector", "bm25", "hybrid"])
        assert len(reports) == 3
        names = {r.strategy for r in reports}
        assert names == {"vector", "bm25", "hybrid"}

    @pytest.mark.asyncio
    async def test_summarize_reports_groups_by_strategy(self):
        r1 = SearchResult(chunk_id="c1", content="foo", final_score=0.9)
        adapter = _FakeKBAdapter({"q1": [r1]})
        tc = RelevanceTestCase(query="q1", kb_ids=["kb1"], expected_chunk_ids=["c1"])
        reports = await run_strategy_comparison(adapter, [tc], strategies=["vector"])
        summary = summarize_reports(reports)
        assert "vector" in summary
        assert "hits@10" in summary["vector"]
        assert "avg_latency_ms" in summary["vector"]


class TestLlmJudgeSummarize:
    def test_empty_list_returns_empty_dict(self):
        assert summarize_judges([]) == {}

    def test_averages_computed(self):
        results = [
            LlmJudgeResult(faithfulness=0.8, completeness=0.7, relevance=0.9, groundedness=0.85, overall=0.81),
            LlmJudgeResult(faithfulness=0.6, completeness=0.5, relevance=0.7, groundedness=0.65, overall=0.61),
        ]
        s = summarize_judges(results)
        assert s["judge_count"] == 2.0
        assert s["avg_faithfulness"] == pytest.approx(0.7, abs=0.01)
        assert s["avg_overall"] == pytest.approx(0.71, abs=0.01)
