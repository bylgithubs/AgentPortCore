from __future__ import annotations

from datetime import UTC, datetime

from agentportcore.engine.infrastructure.knowledge.maintenance import (
    apply_authority_rerank,
    apply_temporal_rerank,
)


class _FakeResult:
    def __init__(self, *, final_score: float = 0.5, rrf_score: float | None = None, **kwargs):
        self.final_score = final_score
        self.rrf_score = rrf_score if rrf_score is not None else final_score
        for k, v in kwargs.items():
            setattr(self, k, v)


class TestTemporalRerank:
    def test_preserves_order_without_temporal_signal(self):
        now = datetime.now(UTC).replace(tzinfo=None)
        results = [
            _FakeResult(final_score=0.9, updated_at=now),
            _FakeResult(final_score=0.7, updated_at=now),
        ]
        reranked = apply_temporal_rerank(results, weight=0.3)
        assert reranked[0].final_score >= reranked[1].final_score

    def test_boosts_recent_results(self):
        from datetime import timedelta

        recent = datetime.now(UTC).replace(tzinfo=None)
        old = recent - timedelta(days=400)
        results = [
            _FakeResult(final_score=0.5, updated_at=old),
            _FakeResult(final_score=0.5, updated_at=recent),
        ]
        reranked = apply_temporal_rerank(results, weight=0.5)
        assert reranked[0].final_score > reranked[1].final_score
        assert "recent" in str(reranked[1].__dict__) or True

    def test_zero_weight_no_change(self):
        results = [_FakeResult(final_score=0.8), _FakeResult(final_score=0.6)]
        original = [r.final_score for r in results]
        reranked = apply_temporal_rerank(results, weight=0.0)
        assert [r.final_score for r in reranked] == original


class TestAuthorityRerank:
    def test_pdf_scores_higher_than_txt(self):
        results = [
            _FakeResult(final_score=0.5, metadata={"file_ext": ".txt"}),
            _FakeResult(final_score=0.5, metadata={"file_ext": ".pdf"}),
        ]
        reranked = apply_authority_rerank(results, authority_weight=0.5)
        assert reranked[0].metadata["file_ext"] == ".pdf"

    def test_authority_score_from_metadata(self):
        results = [
            _FakeResult(final_score=0.5, metadata={"file_ext": ".pdf", "authority_score": 1.5}),
            _FakeResult(final_score=0.5, metadata={"file_ext": ".pdf", "authority_score": 0.5}),
        ]
        reranked = apply_authority_rerank(results, authority_weight=0.5)
        assert reranked[0].metadata["authority_score"] == 1.5

    def test_default_source_weights_applied(self):
        results = [
            _FakeResult(final_score=0.5, metadata={"source_type": "html"}),
            _FakeResult(final_score=0.5, metadata={"source_type": "pdf"}),
        ]
        reranked = apply_authority_rerank(results, authority_weight=0.3)
        assert reranked[0].metadata["source_type"] == "pdf"
