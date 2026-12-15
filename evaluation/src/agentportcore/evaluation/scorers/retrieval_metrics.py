"""RAG 检索质量纯内核：排序指标数学（hits@k / recall@k / MRR / NDCG@k）。

纯函数，零外部依赖：只消费 ``(returned_ids, expected_ids)``，不接触 KB adapter、
不做网络/IO。作为检索指标的单一事实来源，同时被两条链路复用，确保口径一致、不双轨：

  * 引擎运行时 API（``engine...knowledge.evaluations.evaluate_strategy``，
    服务 ``/knowledge/evaluations`` 产品端点）；
  * 统一评测门禁（``eval/rag_gate.py`` 的 v4 item-level evaluator）。

与 ``rag_scorer`` 分工：``rag_scorer`` 测 RAG **生成质量**（ragas，需 LLM）；
本模块测 RAG **检索质量**（排序指标，需真实召回结果），二者指标口径不同、互补不重叠。
"""

from __future__ import annotations

import math
from collections.abc import Iterable

DEFAULT_KS = (1, 3, 5, 10)


def _dcg(relevance: list[int]) -> float:
    total = 0.0
    for i, rel in enumerate(relevance):
        if rel <= 0:
            continue
        total += rel / math.log2(i + 2)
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


def score_retrieval(
    returned_ids: list[str],
    expected_ids: Iterable[str],
    *,
    ks: Iterable[int] = DEFAULT_KS,
) -> dict:
    """对单条查询计算检索排序指标。

    Args:
        returned_ids: 召回结果的 chunk_id 有序列表（按相关性降序）。
        expected_ids: 期望命中的 chunk_id（顺序敏感：MRR 取列表中首个命中的位置）。
        ks: 需要计算 hits@k / recall@k / ndcg@k 的 k 值集合。

    Returns:
        ``{hits_at_k, recall_at_k, mrr, ndcg_at_k, first_hit_pos}``；
        ``hits_at_k[k]`` 为 0/1（该查询在 top-k 是否命中任一期望 chunk），
        ``recall_at_k[k]`` 为 top-k 召回的期望 chunk 占比，
        ``mrr`` 为首个期望命中位置的倒数（未命中为 0.0），
        ``first_hit_pos`` 为首个命中的 0-based 位置（未命中为 -1）。
        无期望 chunk 时所有数值为 0（调用方应自行跳过并记 note）。
    """
    expected_list = [str(x) for x in expected_ids]
    expected_set = set(expected_list)
    k_tuple = tuple(ks)

    first_hit_pos = -1
    for eid in expected_list:
        if eid in returned_ids:
            first_hit_pos = returned_ids.index(eid)
            break

    hits_at_k: dict[int, int] = {}
    recall_at_k: dict[int, float] = {}
    for k in k_tuple:
        top_k = returned_ids[:k]
        hits_at_k[k] = int(any(eid in top_k for eid in expected_list))
        if expected_set:
            recall_at_k[k] = round(len(set(top_k) & expected_set) / len(expected_set), 4)
        else:
            recall_at_k[k] = 0.0

    relevance = [1 if rid in expected_set else 0 for rid in returned_ids]
    ndcg_at_k = {k: _ndcg(relevance, k) for k in k_tuple}

    mrr = round(1.0 / (first_hit_pos + 1), 4) if first_hit_pos >= 0 else 0.0

    return {
        "hits_at_k": hits_at_k,
        "recall_at_k": recall_at_k,
        "mrr": mrr,
        "ndcg_at_k": ndcg_at_k,
        "first_hit_pos": first_hit_pos,
    }


def aggregate_retrieval(per_query: list[dict], *, ks: Iterable[int] = DEFAULT_KS) -> dict:
    """把 ``score_retrieval`` 的逐条结果聚合成报告级均值（与 ``evaluate_strategy`` 同口径）。

    Returns:
        ``{total_queries, hits_at_k, recall_at_k, mrr, ndcg_at_k}``，
        各 k 的均值保留 4 位小数；空集时 mrr=0、各指标均值为 0。
    """
    k_tuple = tuple(ks)
    n = len(per_query)
    hits_sum: dict[int, int] = {k: 0 for k in k_tuple}
    recall_sum: dict[int, float] = {k: 0.0 for k in k_tuple}
    ndcg_sum: dict[int, float] = {k: 0.0 for k in k_tuple}
    mrr_sum = 0.0

    for q in per_query:
        mrr_sum += float(q.get("mrr") or 0.0)
        for k in k_tuple:
            hits_sum[k] += int((q.get("hits_at_k") or {}).get(k, 0))
            recall_sum[k] += float((q.get("recall_at_k") or {}).get(k, 0.0))
            ndcg_sum[k] += float((q.get("ndcg_at_k") or {}).get(k, 0.0))

    return {
        "total_queries": n,
        "hits_at_k": {k: round(hits_sum[k] / n, 4) for k in k_tuple} if n else {k: 0.0 for k in k_tuple},
        "recall_at_k": {k: round(recall_sum[k] / n, 4) for k in k_tuple} if n else {k: 0.0 for k in k_tuple},
        "mrr": round(mrr_sum / n, 4) if n else 0.0,
        "ndcg_at_k": {k: round(ndcg_sum[k] / n, 4) for k in k_tuple} if n else {k: 0.0 for k in k_tuple},
    }


__all__ = ["DEFAULT_KS", "aggregate_retrieval", "score_retrieval"]
