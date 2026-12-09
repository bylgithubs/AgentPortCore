"""RAG 检索质量评测整合的单测：纯内核 + v4 evaluator 契约 + 离线门禁（fake adapter，零 DB/网络）。

覆盖"单一事实来源"的关键口径：
  * ``evaluation.scorers.retrieval_metrics`` 排序指标数学（同时被引擎运行时 API 与门禁复用）；
  * ``eval.rag_gate`` 的 v4 item-level evaluator / run-level 聚合 / 离线批量测量；
  * 离线路径 fail-closed（KB 不可用时结论来源不沉默）。
"""

from __future__ import annotations

import types

import pytest
from agentportcore.evaluation.scorers.retrieval_metrics import (
    DEFAULT_KS,
    aggregate_retrieval,
    score_retrieval,
)

pytestmark = pytest.mark.unit


class _Hit:
    def __init__(self, chunk_id: str):
        self.chunk_id = chunk_id


# ── 内核：score_retrieval 单样本数学 ──────────────────────────────────────────


def test_score_retrieval_perfect_hit():
    s = score_retrieval(["a", "b"], ["a"])
    assert s["hits_at_k"][1] == 1 and s["hits_at_k"][10] == 1
    assert s["recall_at_k"][10] == 1.0
    assert s["mrr"] == 1.0
    assert s["ndcg_at_k"][10] == 1.0
    assert s["first_hit_pos"] == 0


def test_score_retrieval_partial_order_metrics():
    s = score_retrieval(["b", "c", "a"], ["a"])
    assert s["hits_at_k"][1] == 0
    assert s["hits_at_k"][3] == 1 and s["hits_at_k"][5] == 1
    assert s["mrr"] == 0.3333  # 内核 round 到 4 位：首个期望命中在 pos2 → 1/3
    assert abs(s["ndcg_at_k"][10] - 0.5) < 1e-9  # relevance=[0,0,1] → dcg=1/log2(4)=0.5
    assert s["first_hit_pos"] == 2


def test_score_retrieval_miss_returns_zero():
    s = score_retrieval(["x", "y"], ["a"])
    assert all(v == 0 for v in s["hits_at_k"].values())
    assert all(v == 0.0 for v in s["recall_at_k"].values())
    assert s["mrr"] == 0.0 and s["first_hit_pos"] == -1


def test_score_retrieval_empty_expected_all_zero():
    s = score_retrieval(["a", "b"], [])
    assert s["mrr"] == 0.0 and s["first_hit_pos"] == -1
    assert s["hits_at_k"][1] == 0 and s["recall_at_k"][10] == 0.0


def test_score_retrieval_recall_multiple_expected():
    s = score_retrieval(["a", "b", "c"], ["a", "c", "d"])
    assert abs(s["recall_at_k"][10] - (2.0 / 3)) < 1e-4  # 命中 a,c，缺 d
    assert s["hits_at_k"][1] == 1 and s["mrr"] == 1.0


def test_score_retrieval_honours_custom_ks():
    s = score_retrieval(["a"], ["a"], ks=(2, 7))
    assert set(s["hits_at_k"].keys()) == {2, 7}
    assert set(s["recall_at_k"].keys()) == {2, 7}
    assert s["hits_at_k"][2] == 1


# ── 内核：aggregate_retrieval 批量均值 ───────────────────────────────────────


def test_aggregate_retrieval_mean_across_samples():
    samples = [
        score_retrieval(["a"], ["a"]),  # hits@1=1, mrr=1
        score_retrieval(["x"], ["a"]),  # hits@1=0, mrr=0
    ]
    agg = aggregate_retrieval(samples, ks=DEFAULT_KS)
    assert agg["total_queries"] == 2
    assert agg["hits_at_k"][1] == 0.5
    assert agg["hits_at_k"][5] == 0.5
    assert agg["mrr"] == 0.5


def test_aggregate_retrieval_empty_is_zero():
    agg = aggregate_retrieval([], ks=DEFAULT_KS)
    assert agg["total_queries"] == 0
    assert agg["mrr"] == 0.0
    assert agg["hits_at_k"][1] == 0.0 and agg["ndcg_at_k"][10] == 0.0


# ── rag_gate：build_rag_items ────────────────────────────────────────────────


def test_build_rag_items_from_object_and_dict():
    from eval.rag_gate import build_rag_items

    class QA:
        def __init__(self):
            self.id = "q1"
            self.query = "what is python"
            self.answer = "a language"
            self.context_chunk_ids = ["c1", "c2"]

    items = build_rag_items([QA(), {"query": "q2", "answer": "a2", "context_chunk_ids": ["c3"]}], kb_id="kb9")
    assert len(items) == 2
    assert items[0]["input"] == "what is python"
    assert items[0]["expected_output"]["expected_chunk_ids"] == ["c1", "c2"]
    md = items[0]["metadata"]
    assert md["kb_ids"] == ["kb9"] and md["sample_id"] == "q1" and md["level"] == "rag"
    assert items[1]["metadata"]["expected_chunk_ids"] == ["c3"]
    assert items[1]["metadata"]["sample_id"] == "rag-1"  # dict 无 id 时回退索引


# ── rag_gate：retrieval_evaluator（v4 item-level 契约） ───────────────────────


def test_retrieval_evaluator_returns_all_metrics():
    from eval.rag_gate import RAG_SCORE_NAMES, retrieval_evaluator

    ev = retrieval_evaluator(
        input="q",
        output={"returned_chunk_ids": ["b", "c", "a"]},
        expected_output={"expected_chunk_ids": ["a"]},
        metadata={"sample_id": "s1"},
    )
    assert ev is not None
    names = {e["name"]: e["value"] for e in ev}
    assert set(names) == set(RAG_SCORE_NAMES)
    assert names["rag_hits_at_1"] == 0.0 and names["rag_hits_at_3"] == 1.0
    assert abs(names["rag_mrr"] - (1.0 / 3)) < 1e-3
    assert ev[0]["metadata"]["sample_id"] == "s1"
    assert ev[0]["metadata"]["first_hit_pos"] == 2


def test_retrieval_evaluator_skips_when_no_expected():
    from eval.rag_gate import retrieval_evaluator

    assert retrieval_evaluator(input="q", output={"returned_chunk_ids": ["a"]}, metadata={}) is None
    assert retrieval_evaluator(input="q", output={}, metadata={"sample_id": "x"}) is None


def test_retrieval_evaluator_falls_back_to_metadata_returned():
    from eval.rag_gate import retrieval_evaluator

    ev = retrieval_evaluator(
        input="q",
        output=None,
        expected_output={"expected_chunk_ids": ["a"]},
        metadata={"returned_chunk_ids": ["a"], "sample_id": "s2"},
    )
    names = {e["name"]: e["value"] for e in (ev or [])}
    assert names["rag_hits_at_1"] == 1.0 and names["rag_mrr"] == 1.0


# ── rag_gate：run-level 聚合 + 从结果取分 ─────────────────────────────────────


def _make_item_results(per_item: list[dict[str, float]]) -> list[types.SimpleNamespace]:
    irs = []
    for scores in per_item:
        evals = [types.SimpleNamespace(name=n, value=v) for n, v in scores.items()]
        irs.append(types.SimpleNamespace(evaluations=evals))
    return irs


def test_aggregate_and_collect_rag_scores():
    from eval.rag_gate import aggregate_rag_scores, collect_rag_scores_from_result

    irs = _make_item_results(
        [
            {"rag_hits_at_1": 1.0, "rag_hits_at_5": 1.0, "rag_mrr": 1.0},
            {"rag_hits_at_1": 0.0, "rag_hits_at_5": 1.0, "rag_mrr": 0.5},
        ]
    )
    result = types.SimpleNamespace(item_results=irs)
    collected = collect_rag_scores_from_result(result)
    assert collected["rag_hits_at_1"] == 0.5
    assert collected["rag_hits_at_5"] == 1.0
    assert collected["rag_mrr"] == 0.75

    agg = aggregate_rag_scores(item_results=irs)
    assert agg["name"] == "rag_metrics_summary"
    assert agg["value"] == 0.75  # 代表分取 mrr
    assert agg["metadata"]["rag_hits_at_1"] == 0.5


def test_aggregate_rag_scores_empty():
    from eval.rag_gate import aggregate_rag_scores, collect_rag_scores_from_result

    result = types.SimpleNamespace(item_results=[])
    assert aggregate_rag_scores(item_results=[])["value"] == 0.0
    assert collect_rag_scores_from_result(result)["rag_mrr"] == 0.0


# ── rag_gate：离线批量测量（fake adapter，验证检索只做一次 + 回写 + 聚合） ────


def test_run_rag_gate_offline_with_fake_adapter(monkeypatch: pytest.MonkeyPatch):
    from agentportcore.engine.infrastructure.knowledge import adapter as kb_adapter_module

    import eval.rag_gate as rg

    table = {"q1": ["a", "b"], "q2": ["x"]}

    class _FakeAdapter:
        async def search(self, *, kb_ids, query, uid, top_k, retrieval_strategy):
            assert top_k == 5 and retrieval_strategy == "bm25"
            return [_Hit(cid) for cid in table.get(query, [])]

    monkeypatch.setattr(kb_adapter_module, "get_knowledge_base_adapter", lambda: _FakeAdapter())

    items = rg.build_rag_items(
        [
            {"id": "q1", "query": "q1", "answer": "a1", "context_chunk_ids": ["a"]},
            {"id": "q2", "query": "q2", "answer": "a2", "context_chunk_ids": ["a"]},
        ],
        kb_id="kb1",
        strategy="bm25",
        top_k=5,
    )
    out = rg.run_rag_gate_offline(items, strategy="bm25", top_k=5, uid="tester")

    assert out["error"] is None and out["total"] == 2
    # 检索结果写回 metadata，供 v4 复用（消除重复检索）
    assert items[0]["metadata"]["returned_chunk_ids"] == ["a", "b"]
    assert items[1]["metadata"]["returned_chunk_ids"] == ["x"]
    # q1 命中 a（pos0）→ hits@1=1, mrr=1；q2 未命中 → 0；均值 0.5
    assert out["metrics"]["rag_hits_at_1"] == 0.5
    assert out["metrics"]["rag_mrr"] == 0.5
    assert out["mrr"] == 0.5
    assert len(out["results"]) == 2


def test_run_rag_gate_offline_fail_closed_when_kb_unavailable(monkeypatch: pytest.MonkeyPatch):
    from agentportcore.engine.infrastructure.knowledge import adapter as kb_adapter_module

    class _BoomAdapter:
        async def search(self, **kwargs):
            raise RuntimeError("kb down")

    monkeypatch.setattr(kb_adapter_module, "get_knowledge_base_adapter", lambda: _BoomAdapter())

    from eval.rag_gate import RAG_SCORE_NAMES, run_rag_gate_offline

    items = [
        {
            "input": "q",
            "expected_output": {"answer": "a", "expected_chunk_ids": ["c1"]},
            "metadata": {"sample_id": "s1", "kb_ids": ["kb1"], "expected_chunk_ids": ["c1"]},
        }
    ]
    out = run_rag_gate_offline(items)
    assert out["error"]  # fail-closed：不沉默
    assert all(out["metrics"][n] == 0.0 for n in RAG_SCORE_NAMES)
    assert out["mrr"] == 0.0
