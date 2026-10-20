from __future__ import annotations

import pytest
from agenthexcore.engine.domain.ports.vector_store import VectorHit
from agenthexcore.engine.infrastructure.knowledge.graph.retriever import (
    GraphHit,
    _extract_keywords,
)
from agenthexcore.engine.infrastructure.knowledge.retrieval.rrf_fusion import FusedHit, rrf_fuse
from agenthexcore.engine.infrastructure.knowledge.retrieval.sparse_retriever import SparseHit


class TestExtractKeywords:
    def test_basic_english_query(self):
        result = _extract_keywords("What is the relationship between Python and machine learning?")
        assert "python" in result
        assert "machine" in result
        assert "learning" in result
        assert "relationship" in result
        assert "what" not in result
        assert "the" not in result
        assert "is" not in result

    def test_chinese_stopwords_not_split(self):
        result = _extract_keywords("人工智能 机器学习 的 关系")
        assert "人工智能" in result
        assert "机器学习" in result
        assert "的" not in result
        assert "什么" not in result

    def test_short_tokens_filtered(self):
        result = _extract_keywords("A B cat is on X")
        assert "cat" in result
        assert "on" not in result
        assert "is" not in result
        assert "a" not in result

    def test_punctuation_stripped(self):
        result = _extract_keywords("Python! Is great? No, wait... Yes!")
        assert "python" in result
        assert "great" in result
        assert "wait" in result

    def test_lowercased(self):
        result = _extract_keywords("PYTHON Machine Learning")
        assert result == ["python", "machine", "learning"]

    def test_empty_query(self):
        assert _extract_keywords("") == []

    def test_only_stopwords(self):
        assert _extract_keywords("the is a of to in") == []

    def test_max_10_keywords(self):
        long_query = " ".join([f"unique_word_{i}" for i in range(20)])
        result = _extract_keywords(long_query)
        assert len(result) == 10
        assert result[0] == "unique_word_0"
        assert result[-1] == "unique_word_9"

    def test_mixed_whitespace(self):
        result = _extract_keywords("  hello   world  foo  bar  ")
        assert "hello" in result
        assert "world" in result


class TestRrfFusion:
    def _vh(self, cid: str, score: float = 0.9, content: str = "") -> VectorHit:
        return VectorHit(chunk_id=cid, content=content or cid, score=score)

    def _sh(self, cid: str, score: float = 0.85, content: str = "") -> SparseHit:
        return SparseHit(chunk_id=cid, content=content or cid, score=score)

    def _gh(self, cid: str, score: float = 0.8, content: str = "") -> GraphHit:
        return GraphHit(chunk_id=cid, content=content or cid, score=score)

    def test_empty_inputs(self):
        result = rrf_fuse([], [])
        assert result == []

    def test_only_dense(self):
        dense = [self._vh("a", 0.9), self._vh("b", 0.8), self._vh("c", 0.7)]
        result = rrf_fuse(dense, [], k=60, dense_weight=0.6, sparse_weight=0.4)
        assert len(result) == 3
        assert result[0].chunk_id == "a"
        assert result[0].dense_score == 0.9
        assert result[0].sparse_score is None

    def test_only_sparse(self):
        sparse = [self._sh("x", 0.9), self._sh("y", 0.8)]
        result = rrf_fuse([], sparse, k=60)
        assert len(result) == 2
        assert result[0].chunk_id == "x"
        assert result[0].sparse_score == 0.9

    def test_dense_and_sparse_overlap(self):
        dense = [self._vh("a", 0.95), self._vh("b", 0.8)]
        sparse = [self._sh("a", 0.9), self._sh("c", 0.7)]
        result = rrf_fuse(dense, sparse, k=60, dense_weight=0.6, sparse_weight=0.4)
        assert len(result) == 3
        ids = [h.chunk_id for h in result]
        assert ids[0] == "a"
        fused_a = result[ids.index("a")]
        assert fused_a.dense_score == 0.95
        assert fused_a.sparse_score == 0.9
        assert fused_a.rrf_score > 0

    def test_rrf_score_decreases_with_rank(self):
        dense = [self._vh(f"chunk_{i}", 0.9 - i * 0.05) for i in range(5)]
        sparse: list[SparseHit] = []
        result = rrf_fuse(dense, sparse, k=60)
        rrf_scores = [h.rrf_score for h in result]
        assert rrf_scores == sorted(rrf_scores, reverse=True)

    def test_rrf_k_parameter_affects_decay(self):
        dense = [self._vh("a", 0.9), self._vh("b", 0.8)]
        small_k = rrf_fuse(dense, [], k=10)
        large_k = rrf_fuse(dense, [], k=100)
        gap_small = small_k[0].rrf_score - small_k[1].rrf_score
        gap_large = large_k[0].rrf_score - large_k[1].rrf_score
        assert gap_small > gap_large

    def test_weighted_fusion(self):
        dense = [self._vh("a", 0.9)]
        sparse = [self._sh("b", 0.9)]
        heavy_dense = rrf_fuse(dense, sparse, k=60, dense_weight=0.9, sparse_weight=0.1)
        heavy_sparse = rrf_fuse(dense, sparse, k=60, dense_weight=0.1, sparse_weight=0.9)
        heavy_dense_scores = {h.chunk_id: h.rrf_score for h in heavy_dense}
        heavy_sparse_scores = {h.chunk_id: h.rrf_score for h in heavy_sparse}
        assert heavy_dense_scores["a"] > heavy_dense_scores["b"]
        assert heavy_sparse_scores["b"] > heavy_sparse_scores["a"]

    def test_graph_hits_included(self):
        dense = [self._vh("a", 0.9)]
        sparse = [self._sh("b", 0.8)]
        graph = [self._gh("c", 0.7)]
        result = rrf_fuse(dense, sparse, graph_hits=graph, k=60, graph_weight=0.2)
        ids = [h.chunk_id for h in result]
        assert "a" in ids
        assert "b" in ids
        assert "c" in ids
        c_hit = next(h for h in result if h.chunk_id == "c")
        assert c_hit.graph_score == 0.7

    def test_graph_hits_none_ignored(self):
        dense = [self._vh("a", 0.9)]
        sparse = [self._sh("b", 0.8)]
        result = rrf_fuse(dense, sparse, graph_hits=None, k=60)
        ids = [h.chunk_id for h in result]
        assert "a" in ids
        assert "b" in ids

    def test_graph_hits_empty_list_ignored(self):
        dense = [self._vh("a", 0.9)]
        sparse = [self._sh("b", 0.8)]
        result = rrf_fuse(dense, sparse, graph_hits=[], k=60)
        assert len(result) == 2

    def test_fusedhit_type(self):
        result = rrf_fuse([self._vh("a", 0.9)], [])
        assert isinstance(result[0], FusedHit)


class TestHybridSearchIntegration:
    @pytest.mark.asyncio
    async def test_vector_strategy_dense_only(self, monkeypatch):
        from agenthexcore.engine.infrastructure.knowledge.retrieval import engine

        async def fake_dense(*args, **kwargs):
            return [VectorHit(chunk_id="c1", content="doc1", score=0.92)]

        monkeypatch.setattr(engine, "dense_retrieve", fake_dense)
        monkeypatch.setattr(
            engine,
            "get_settings",
            lambda: type(
                "S",
                (),
                {
                    "knowledge_default_embedding_model": "text-embedding-v3",
                    "knowledge_default_embedding_dim": 1024,
                    "knowledge_dense_recall_top_k": 20,
                    "knowledge_sparse_recall_top_k": 20,
                    "knowledge_rerank_top_k": 10,
                    "knowledge_sparse_retriever_enabled": True,
                    "knowledge_graph_retriever_enabled": False,
                    "knowledge_trgm_retriever_enabled": False,
                    "knowledge_circuit_breaker_enabled": False,
                    "knowledge_cb_failure_threshold": 5,
                    "knowledge_cb_recovery_seconds": 30,
                },
            )(),
        )

        results = await engine.hybrid_search(["kb1"], "test query", uid="u1", strategy="vector", top_k=5)
        assert len(results) == 1
        assert results[0].chunk_id == "c1"
        assert results[0].source == "dense"
        assert results[0].final_score == 1.0

    @pytest.mark.asyncio
    async def test_bm25_strategy_sparse_only(self, monkeypatch):
        from agenthexcore.engine.infrastructure.knowledge.retrieval import engine
        from agenthexcore.engine.infrastructure.knowledge.retrieval.sparse_retriever import SparseHit

        async def fake_sparse(*args, **kwargs):
            return [SparseHit(chunk_id="s1", content="sparse doc", score=0.88)]

        monkeypatch.setattr(engine, "sparse_retrieve", fake_sparse)
        monkeypatch.setattr(
            engine,
            "get_settings",
            lambda: type(
                "S",
                (),
                {
                    "knowledge_default_embedding_model": "text-embedding-v3",
                    "knowledge_default_embedding_dim": 1024,
                    "knowledge_dense_recall_top_k": 20,
                    "knowledge_sparse_recall_top_k": 20,
                    "knowledge_rerank_top_k": 10,
                    "knowledge_sparse_retriever_enabled": True,
                    "knowledge_graph_retriever_enabled": False,
                    "knowledge_trgm_retriever_enabled": False,
                    "knowledge_circuit_breaker_enabled": False,
                    "knowledge_cb_failure_threshold": 5,
                    "knowledge_cb_recovery_seconds": 30,
                },
            )(),
        )

        results = await engine.hybrid_search(["kb1"], "test", uid="u1", strategy="bm25", top_k=5)
        assert len(results) == 1
        assert results[0].chunk_id == "s1"
        assert results[0].source == "sparse"

    @pytest.mark.asyncio
    async def test_hybrid_rrf_returns_fused(self, monkeypatch):
        from agenthexcore.engine.infrastructure.knowledge.retrieval import engine

        async def fake_dense(*args, **kwargs):
            return [VectorHit(chunk_id="d1", content="dense doc", score=0.9)]

        async def fake_sparse(*args, **kwargs):
            return [SparseHit(chunk_id="s1", content="sparse doc", score=0.85)]

        monkeypatch.setattr(engine, "dense_retrieve", fake_dense)
        monkeypatch.setattr(engine, "sparse_retrieve", fake_sparse)
        monkeypatch.setattr(
            engine,
            "get_settings",
            lambda: type(
                "S",
                (),
                {
                    "knowledge_default_embedding_model": "text-embedding-v3",
                    "knowledge_default_embedding_dim": 1024,
                    "knowledge_dense_recall_top_k": 20,
                    "knowledge_sparse_recall_top_k": 20,
                    "knowledge_rerank_top_k": 10,
                    "knowledge_sparse_retriever_enabled": True,
                    "knowledge_graph_retriever_enabled": False,
                    "knowledge_trgm_retriever_enabled": False,
                    "knowledge_circuit_breaker_enabled": False,
                    "knowledge_cb_failure_threshold": 5,
                    "knowledge_cb_recovery_seconds": 30,
                },
            )(),
        )

        results = await engine.hybrid_search(["kb1"], "query", uid="u1", strategy="hybrid", top_k=5)
        assert len(results) == 2
        assert results[0].source == "hybrid_rrf"
        assert all(r.rrf_score > 0 for r in results)

    @pytest.mark.asyncio
    async def test_reranker_disabled_falls_back_to_rrf(self, monkeypatch):
        from agenthexcore.engine.infrastructure.knowledge.retrieval import engine

        async def fake_dense(*args, **kwargs):
            return [VectorHit(chunk_id="d1", content="c", score=0.9)]

        async def fake_sparse(*args, **kwargs):
            return []

        monkeypatch.setattr(engine, "dense_retrieve", fake_dense)
        monkeypatch.setattr(engine, "sparse_retrieve", fake_sparse)
        monkeypatch.setattr(
            engine,
            "get_settings",
            lambda: type(
                "S",
                (),
                {
                    "knowledge_default_embedding_model": "text-embedding-v3",
                    "knowledge_default_embedding_dim": 1024,
                    "knowledge_dense_recall_top_k": 20,
                    "knowledge_sparse_recall_top_k": 20,
                    "knowledge_rerank_top_k": 10,
                    "knowledge_sparse_retriever_enabled": True,
                    "knowledge_graph_retriever_enabled": False,
                    "knowledge_trgm_retriever_enabled": False,
                    "knowledge_circuit_breaker_enabled": False,
                    "knowledge_cb_failure_threshold": 5,
                    "knowledge_cb_recovery_seconds": 30,
                },
            )(),
        )

        results = await engine.hybrid_search(
            ["kb1"],
            "q",
            uid="u1",
            strategy="hybrid_rerank",
            reranker_enabled=False,
            top_k=5,
        )
        assert len(results) == 1
        assert results[0].source == "hybrid_rrf"

    @pytest.mark.asyncio
    async def test_empty_kb_ids_returns_empty(self, monkeypatch):
        from agenthexcore.engine.infrastructure.knowledge.retrieval import engine

        monkeypatch.setattr(
            engine,
            "get_settings",
            lambda: type(
                "S",
                (),
                {
                    "knowledge_default_embedding_model": "text-embedding-v3",
                    "knowledge_default_embedding_dim": 1024,
                    "knowledge_dense_recall_top_k": 20,
                    "knowledge_sparse_recall_top_k": 20,
                    "knowledge_rerank_top_k": 10,
                    "knowledge_sparse_retriever_enabled": True,
                    "knowledge_graph_retriever_enabled": False,
                    "knowledge_trgm_retriever_enabled": False,
                    "knowledge_circuit_breaker_enabled": False,
                    "knowledge_cb_failure_threshold": 5,
                    "knowledge_cb_recovery_seconds": 30,
                },
            )(),
        )

        results = await engine.hybrid_search([], "query", uid="u1", strategy="hybrid")
        assert isinstance(results, list)


@pytest.mark.asyncio
async def test_normalize_final_scores_all_equal():
    from agenthexcore.engine.domain.ports.knowledge_base import SearchResult
    from agenthexcore.engine.infrastructure.knowledge.retrieval.engine import _normalize_final_scores

    results = [SearchResult(chunk_id=f"c{i}", content=f"x{i}", kb_id="kb", uid="u", final_score=0.5) for i in range(3)]
    normalized = _normalize_final_scores(results)
    assert len(normalized) == 3
    assert all(r.final_score == 1.0 for r in normalized)


@pytest.mark.asyncio
async def test_normalize_final_scores_single_result():
    from agenthexcore.engine.domain.ports.knowledge_base import SearchResult
    from agenthexcore.engine.infrastructure.knowledge.retrieval.engine import _normalize_final_scores

    results = [
        SearchResult(chunk_id="c1", content="x", kb_id="kb", uid="u", final_score=0.5),
    ]
    normalized = _normalize_final_scores(results)
    assert len(normalized) == 1
    assert normalized[0].final_score == 1.0


@pytest.mark.asyncio
async def test_normalize_final_scores_empty():
    from agenthexcore.engine.infrastructure.knowledge.retrieval.engine import _normalize_final_scores

    assert _normalize_final_scores([]) == []


@pytest.mark.asyncio
async def test_normalize_final_scores_linear_spread():
    from agenthexcore.engine.domain.ports.knowledge_base import SearchResult
    from agenthexcore.engine.infrastructure.knowledge.retrieval.engine import _normalize_final_scores

    results = [
        SearchResult(chunk_id=f"c{i}", content=f"x{i}", kb_id="kb", uid="u", final_score=float(i)) for i in range(5)
    ]
    normalized = _normalize_final_scores(results)
    scores = [r.final_score for r in normalized]
    assert scores[0] == 0.0
    assert scores[-1] == 1.0
    assert scores[1] == pytest.approx(0.25, abs=1e-6)
    assert scores[2] == pytest.approx(0.5, abs=1e-6)
    assert scores[3] == pytest.approx(0.75, abs=1e-6)
