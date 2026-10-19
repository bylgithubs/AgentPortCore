from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RelevanceTestCase:
    query: str
    kb_ids: list[str]
    expected_chunk_ids: list[str] = field(default_factory=list)
    expected_keywords: list[str] = field(default_factory=list)


@dataclass
class EvaluationReport:
    strategy: str
    total_queries: int
    hits_at_k: dict[int, float] = field(default_factory=dict)
    recall_at_k: dict[int, float] = field(default_factory=dict)
    mrr: float = 0.0
    ndcg_at_k: dict[int, float] = field(default_factory=dict)
    keyword_recall: float = 0.0
    avg_latency_ms: float = 0.0
    notes: list[str] = field(default_factory=list)


def _dcg(relevance: list[int]) -> float:
    total = 0.0
    for i, rel in enumerate(relevance):
        if rel <= 0:
            continue
        total += rel / __import__("math").log2(i + 2)
    return total


def _ndcg(relevance: list[int], k: int) -> float:
    if not relevance:
        return 0.0
    at_k = relevance[:k]
    dcg = _dcg(at_k)
    ideal = sorted(relevance, reverse=True)[:k]
    idcg = _dcg(ideal)
    if idcg == 0:
        return 0.0
    return round(dcg / idcg, 4)


async def evaluate_strategy(
    adapter: Any,
    test_cases: list[RelevanceTestCase],
    *,
    strategy: str = "hybrid_rerank",
    top_k: int = 10,
) -> EvaluationReport:
    import time

    report = EvaluationReport(strategy=strategy, total_queries=len(test_cases))
    if not test_cases:
        return report

    mrr_accum = 0.0
    hits_at_k_sum: dict[int, int] = {k: 0 for k in (1, 3, 5, 10)}
    recall_at_k_sum: dict[int, float] = {k: 0.0 for k in (1, 3, 5, 10)}
    ndcg_sum: dict[int, float] = {k: 0.0 for k in (1, 3, 5, 10)}
    keyword_hits = 0
    keyword_total = 0
    latency_sum = 0.0
    latency_count = 0

    for tc in test_cases:
        _t = time.perf_counter()
        results = await adapter.search(
            kb_ids=tc.kb_ids,
            query=tc.query,
            uid="eval-user",
            top_k=top_k,
            retrieval_strategy=strategy,
        )
        latency_ms = (time.perf_counter() - _t) * 1000
        latency_sum += latency_ms
        latency_count += 1

        returned_ids = [r.chunk_id for r in results]
        expected = set(tc.expected_chunk_ids)

        if expected:
            first_hit_pos = -1
            for idx, eid in enumerate(tc.expected_chunk_ids):
                if eid in returned_ids:
                    first_hit_pos = returned_ids.index(eid)
                    break

            if first_hit_pos >= 0:
                mrr_accum += 1.0 / (first_hit_pos + 1)

            for k in (1, 3, 5, 10):
                hits_at_k_sum[k] += int(any(eid in returned_ids[:k] for eid in tc.expected_chunk_ids))
                retrieved_k = set(returned_ids[:k])
                relevant_retrieved = retrieved_k & expected
                recall_at_k_sum[k] += len(relevant_retrieved) / len(expected)

            relevance = [1 if rid in expected else 0 for rid in returned_ids]
            for k in (1, 3, 5, 10):
                ndcg_sum[k] += _ndcg(relevance, k)
        else:
            report.notes.append(f"test case '{tc.query}' has no expected_chunk_ids")

        if tc.expected_keywords:
            returned_text = " ".join(getattr(r, "content", "") or "" for r in results[:5]).lower()
            kw_hit = 0
            for kw in tc.expected_keywords:
                keyword_total += 1
                if kw.lower() in returned_text:
                    kw_hit += 1
                    keyword_hits += 1
            if kw_hit == 0 and tc.expected_keywords:
                report.notes.append(f"test case '{tc.query}' keywords not found in top results")

    n = len(test_cases)
    report.mrr = round(mrr_accum / n, 4) if n else 0.0
    report.hits_at_k = {k: round(v / n, 4) for k, v in hits_at_k_sum.items()}
    report.recall_at_k = {k: round(v / n, 4) for k, v in recall_at_k_sum.items()}
    report.ndcg_at_k = {k: round(v / n, 4) for k, v in ndcg_sum.items()}
    report.keyword_recall = round(keyword_hits / keyword_total, 4) if keyword_total else 0.0
    report.avg_latency_ms = round(latency_sum / latency_count, 2) if latency_count else 0.0

    return report


async def run_strategy_comparison(
    adapter: Any,
    test_cases: list[RelevanceTestCase],
    *,
    strategies: list[str] | None = None,
    top_k: int = 10,
) -> list[EvaluationReport]:
    if strategies is None:
        from agentmesh.engine.config.settings import get_settings
        default = get_settings().knowledge_default_strategy
        strategies = [default, "hybrid", "vector", "bm25", "graph"]

    reports: list[EvaluationReport] = []
    for s in strategies:
        try:
            r = await evaluate_strategy(adapter, test_cases, strategy=s, top_k=top_k)
            reports.append(r)
        except Exception as exc:
            reports.append(
                EvaluationReport(strategy=s, total_queries=len(test_cases), notes=[f"eval failed: {exc}"])
            )
    return reports


def summarize_reports(reports: list[EvaluationReport]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for r in reports:
        summary[r.strategy] = {
            "hits@10": r.hits_at_k.get(10, 0.0),
            "recall@10": r.recall_at_k.get(10, 0.0),
            "mrr": r.mrr,
            "ndcg@10": r.ndcg_at_k.get(10, 0.0),
            "keyword_recall": r.keyword_recall,
            "avg_latency_ms": r.avg_latency_ms,
        }
    return summary