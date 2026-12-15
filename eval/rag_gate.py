"""RAG 检索质量门禁（hits@k / recall@k / MRR / NDCG）。

与 L1/L2/L3 对称的四件套结构，单一事实来源，同时服务两条链路，口径一致、不双轨：

  * 本地决策：``run_rag_gate_offline(items)`` 直接调用 KB adapter 做真实检索，
    用 ``evaluation.scorers.retrieval_metrics`` 内核算分，永远以本地结果为门禁
    结论来源（不依赖 Langfuse 平台是否可用；但依赖 KB / embedding 基础设施，
    其不可用时 fail-closed）。
  * 统一测量落库：``retrieval_evaluator`` 作为 Langfuse v4 Experiment 的
    item-level code evaluator 并入同一 run 落库展示；``rag_retrieval_task``
    回传本地已召回的 chunk_id（避免重复检索），evaluator 用同一内核复算，
    保证线上线下口径一致。

与 ``rag_scorer`` 分工：``rag_scorer`` 测 RAG **生成质量**（ragas，需 LLM）；
本模块测 RAG **检索质量**（排序指标，需真实召回结果），二者指标口径不同、
互补不重叠，分别注册为独立 evaluator。

检索只在本地离线路径做一次：召回的 chunk_id 写回 item.metadata，v4 task 直接
回传，v4 evaluator 仅做纯算分（零额外检索），消除重复 KB 调用。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from agentportcore.evaluation.scorers.retrieval_metrics import (
    DEFAULT_KS,
    aggregate_retrieval,
    score_retrieval,
)

# 落库 / 报告的指标名集合（与原 eval_ragas summary 对齐，保证平台展示口径不变）。
RAG_SCORE_NAMES = (
    "rag_hits_at_1",
    "rag_hits_at_3",
    "rag_hits_at_5",
    "rag_hits_at_10",
    "rag_recall_at_10",
    "rag_mrr",
    "rag_ndcg_at_10",
)
# 默认阻断阈值（CI 现行内联阈值的单一事实来源化；可被 gate_config.rag.thresholds 覆盖）。
RAG_DEFAULT_BLOCKING_THRESHOLDS = {
    "hits_at_1": 0.25,
    "hits_at_5": 0.55,
}
DEFAULT_STRATEGY = "hybrid_rerank"
DEFAULT_TOP_K = 10
DEFAULT_UID = "eval-user"


# ── benchmark → v4 items（同一份 dict 既喂本地离线也喂 v4） ─────────────────


def build_rag_items(
    benchmark: list[Any],
    *,
    kb_id: str,
    strategy: str = DEFAULT_STRATEGY,
    top_k: int = DEFAULT_TOP_K,
) -> list[dict[str, Any]]:
    """把引擎生成的 benchmark（``BenchmarkQA`` 列表或等价 dict）转成 v4 items。

    item 结构对齐 run_experiment.to_v4_items：
      input=query, expected_output={answer, expected_chunk_ids},
      metadata 携带 kb_ids / expected_chunk_ids / strategy / top_k / sample_id。
    """
    items: list[dict[str, Any]] = []
    for idx, b in enumerate(benchmark):
        query = getattr(b, "query", None) or (b.get("query") if isinstance(b, dict) else None) or ""
        answer = getattr(b, "answer", None) or (b.get("answer") if isinstance(b, dict) else "") or ""
        chunk_ids = getattr(b, "context_chunk_ids", None)
        if chunk_ids is None and isinstance(b, dict):
            chunk_ids = b.get("context_chunk_ids") or b.get("expected_chunk_ids") or []
        chunk_ids = list(chunk_ids or [])
        bid = getattr(b, "id", None) or (b.get("id") if isinstance(b, dict) else None) or f"rag-{idx}"
        items.append(
            {
                "input": query,
                "expected_output": {"answer": answer, "expected_chunk_ids": chunk_ids},
                "metadata": {
                    "sample_id": str(bid),
                    "level": "rag",
                    "tags": ["suite:rag_retrieval"],
                    "kb_ids": [kb_id],
                    "expected_chunk_ids": chunk_ids,
                    "strategy": strategy,
                    "top_k": top_k,
                },
            }
        )
    return items


def _expected_chunk_ids(item: dict[str, Any]) -> list[str]:
    md = item.get("metadata") or {}
    if isinstance(md, dict) and md.get("expected_chunk_ids"):
        return [str(x) for x in md["expected_chunk_ids"]]
    exp = item.get("expected_output") or item.get("expected") or {}
    if isinstance(exp, dict):
        return [str(x) for x in (exp.get("expected_chunk_ids") or [])]
    return []


# ── 单样本算分（纯内核，task/evaluator/离线共用） ────────────────────────────


def _score_from_returned(returned_ids: list[str], expected_ids: list[str]) -> dict[str, Any]:
    return score_retrieval(returned_ids, expected_ids, ks=DEFAULT_KS)


def _metric_value(scores: dict[str, Any], name: str) -> float | None:
    """把内核返回结构映射到落库指标名。"""
    if name.startswith("rag_hits_at_"):
        k = int(name.rsplit("_", 1)[-1])
        return float(scores["hits_at_k"].get(k, 0.0))
    if name == "rag_recall_at_10":
        return float(scores["recall_at_k"].get(10, 0.0))
    if name == "rag_mrr":
        return float(scores["mrr"])
    if name == "rag_ndcg_at_10":
        return float(scores["ndcg_at_k"].get(10, 0.0))
    return None


# ── 离线门禁（批量，真实检索，门禁结论来源） ─────────────────────────────────


async def _run_offline_async(
    items: list[dict[str, Any]],
    *,
    strategy: str,
    top_k: int,
    uid: str,
) -> list[dict[str, Any]]:
    from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

    adapter = get_knowledge_base_adapter()
    out: list[dict[str, Any]] = []
    for item in items:
        md = item.get("metadata") or {}
        query = item.get("input") or md.get("query") or ""
        kb_ids = list(md.get("kb_ids") or [])
        expected = _expected_chunk_ids(item)
        t0 = time.perf_counter()
        results = await adapter.search(
            kb_ids=kb_ids,
            query=query,
            uid=uid,
            top_k=top_k,
            retrieval_strategy=strategy,
        )
        latency_ms = (time.perf_counter() - t0) * 1000
        returned = [getattr(r, "chunk_id", "") for r in results]
        scores = _score_from_returned(returned, expected)
        # 回写召回结果到 metadata，供 v4 task 直接回传（消除重复检索）
        if isinstance(md, dict):
            md["returned_chunk_ids"] = returned
            md["retrieval_latency_ms"] = round(latency_ms, 2)
        out.append(
            {
                "sample_id": str(md.get("sample_id") or item.get("sample_id") or ""),
                "query": query,
                "expected_chunk_ids": expected,
                "returned_chunk_ids": returned,
                "scores": scores,
                "latency_ms": round(latency_ms, 2),
            }
        )
    return out


def run_rag_gate_offline(
    items: list[dict[str, Any]],
    *,
    strategy: str = DEFAULT_STRATEGY,
    top_k: int = DEFAULT_TOP_K,
    uid: str = DEFAULT_UID,
) -> dict[str, Any]:
    """RAG 检索质量本地批量测量（门禁结论唯一来源）。

    真实调用 KB adapter 检索，用内核算分并聚合。检索结果写回 item.metadata，
    供后续 v4 落库复用，不重复检索。

    返回结构：
      {
        "total": int, "metrics": {name: avg}, "mrr": float,
        "results": [per-sample], "failures": [低分样本 drill-down],
        "duration_s": float, "error": str|None,
      }
    """
    t0 = time.time()
    try:
        per_sample = asyncio.run(_run_offline_async(items, strategy=strategy, top_k=top_k, uid=uid))
    except Exception as exc:
        return {
            "total": len(items),
            "metrics": {n: 0.0 for n in RAG_SCORE_NAMES},
            "mrr": 0.0,
            "results": [],
            "failures": [],
            "duration_s": round(time.time() - t0, 3),
            "error": f"{type(exc).__name__}: {exc}",
        }

    agg = aggregate_retrieval([s["scores"] for s in per_sample], ks=DEFAULT_KS)
    metrics: dict[str, float] = {}
    for name in RAG_SCORE_NAMES:
        v = _metric_value(
            {
                "hits_at_k": agg["hits_at_k"],
                "recall_at_k": agg["recall_at_k"],
                "mrr": agg["mrr"],
                "ndcg_at_k": agg["ndcg_at_k"],
            },
            name,
        )
        metrics[name] = round(v, 4) if v is not None else 0.0
    return {
        "total": len(per_sample),
        "metrics": metrics,
        "mrr": agg["mrr"],
        "results": per_sample,
        "failures": [],
        "duration_s": round(time.time() - t0, 3),
        "error": None,
    }


# ── v4 Experiment 复用：task + item-level evaluator（同口径复算落库） ────────


def rag_retrieval_task(item: Any) -> Any:
    """v4 task：回传本地已召回的 chunk_id（离线路径写回 metadata），不重复检索。

    若 metadata 未携带 returned_chunk_ids（如单独跑 v4 测量），则退化为现场检索，
    保证 task 总能产出 output 供 evaluator 算分。
    """
    item_dict = item if isinstance(item, dict) else {}
    md = item_dict.get("metadata") or {}
    returned = md.get("returned_chunk_ids") if isinstance(md, dict) else None
    if returned:
        return {"returned_chunk_ids": list(returned), "source": "local_cache"}

    query = item_dict.get("input") or (md.get("query") if isinstance(md, dict) else "") or ""
    kb_ids = list(md.get("kb_ids") or []) if isinstance(md, dict) else []
    strategy = md.get("strategy", DEFAULT_STRATEGY) if isinstance(md, dict) else DEFAULT_STRATEGY
    top_k = int(md.get("top_k", DEFAULT_TOP_K)) if isinstance(md, dict) else DEFAULT_TOP_K
    uid = DEFAULT_UID

    async def _search() -> list[str]:
        from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

        adapter = get_knowledge_base_adapter()
        results = await adapter.search(kb_ids=kb_ids, query=query, uid=uid, top_k=top_k, retrieval_strategy=strategy)
        return [getattr(r, "chunk_id", "") for r in results]

    try:
        returned = asyncio.run(_search())
    except Exception:
        returned = []
    return {"returned_chunk_ids": returned, "source": "live"}


def _parse_returned(output: Any, metadata: Any) -> list[str]:
    if isinstance(output, dict):
        raw = output.get("returned_chunk_ids")
        if isinstance(raw, list):
            return [str(x) for x in raw]
    if isinstance(output, str):
        try:
            parsed = json.loads(output)
            if isinstance(parsed, dict) and isinstance(parsed.get("returned_chunk_ids"), list):
                return [str(x) for x in parsed["returned_chunk_ids"]]
        except (ValueError, TypeError):
            pass
    md = metadata or {}
    if isinstance(md, dict) and isinstance(md.get("returned_chunk_ids"), list):
        return [str(x) for x in md["returned_chunk_ids"]]
    return []


def retrieval_evaluator(
    *,
    input: Any = None,
    output: Any = None,
    expected_output: Any = None,
    metadata: Any = None,
    **_kwargs: Any,
) -> list[dict[str, Any]] | None:
    """Langfuse v4 item-level code evaluator：对单条查询算检索排序指标并落库。

    从 task output（或 metadata 回退）解析 returned_chunk_ids，从 metadata /
    expected_output 取 expected_chunk_ids，用与离线完全相同的内核算分。
    无期望 chunk 的样本返回 ``None``（SKIPPED），不写入分数（避免 0 分污染均值）。
    一次返回多条 NUMERIC 分（hits@1/3/5/10、recall@10、mrr、ndcg@10），
    与原 eval_ragas summary 对齐，平台 UI 可逐指标看分布与漂移。
    """
    md = metadata or {}
    expected = _expected_chunk_ids({"metadata": md, "expected_output": expected_output})
    if not expected:
        return None
    returned = _parse_returned(output, md)
    scores = _score_from_returned(returned, expected)
    sample_id = md.get("sample_id") if isinstance(md, dict) else None
    common_meta = {
        "sample_id": sample_id,
        "expected_count": len(expected),
        "returned_count": len(returned),
        "first_hit_pos": scores["first_hit_pos"],
    }
    out: list[dict[str, Any]] = []
    for name in RAG_SCORE_NAMES:
        v = _metric_value(scores, name)
        if v is None:
            continue
        out.append({"name": name, "value": round(v, 4), "metadata": common_meta})
    return out


# v4 Experiment 复算用的 RAG evaluator 列表（本地决策同口径 + 平台落库展示）。
RAG_EVALUATORS = [retrieval_evaluator]


# ── run_evaluators：实验级聚合（下沉到 v4 由平台算，本地仅取分校验） ────────


def aggregate_rag_scores(*, item_results: Any = None, **_kwargs: Any) -> dict[str, Any]:
    """v4 run-level evaluator：聚合各检索指标的实验级均分，返回一条 summary score。

    返回 ``{"name": "rag_metrics_summary", "value": <mrr>, "metadata": {各指标均值}}``，
    value 取 mrr 作为代表分（平台 run-level 分需标量），各指标均值放 metadata
    供平台展示；本地决策仍以 item-level 逐指标均值为准（见 collect_rag_scores_from_result）。
    """
    per_metric: dict[str, list[float]] = {n: [] for n in RAG_SCORE_NAMES}
    for ir in getattr(item_results, "__iter__", lambda: [])() or []:
        for ev in getattr(ir, "evaluations", []) or []:
            name = getattr(ev, "name", None)
            if name in per_metric:
                v = getattr(ev, "value", None)
                if isinstance(v, (int, float)):
                    per_metric[name].append(float(v))
    metrics = {n: round(sum(vals) / len(vals), 4) if vals else 0.0 for n, vals in per_metric.items()}
    return {
        "name": "rag_metrics_summary",
        "value": metrics.get("rag_mrr", 0.0),
        "metadata": metrics,
    }


def collect_rag_scores_from_result(result: Any) -> dict[str, float]:
    """从 v4 返回结果提取各检索指标的 item-level 均分（平台测量校验源）。

    与 run_experiment._aggregate_v4_layer 同构：无分指标默认 0.0。
    """
    per_metric: dict[str, list[float]] = {n: [] for n in RAG_SCORE_NAMES}
    for ir in getattr(result, "item_results", []) or []:
        for ev in getattr(ir, "evaluations", []) or []:
            name = getattr(ev, "name", None)
            if name in per_metric:
                v = getattr(ev, "value", None)
                if isinstance(v, (int, float)):
                    per_metric[name].append(float(v))
    return {n: round(sum(vals) / len(vals), 4) if vals else 0.0 for n, vals in per_metric.items()}


__all__ = [
    "DEFAULT_KS",
    "DEFAULT_STRATEGY",
    "DEFAULT_TOP_K",
    "DEFAULT_UID",
    "RAG_DEFAULT_BLOCKING_THRESHOLDS",
    "RAG_EVALUATORS",
    "RAG_SCORE_NAMES",
    "aggregate_rag_scores",
    "build_rag_items",
    "collect_rag_scores_from_result",
    "rag_retrieval_task",
    "retrieval_evaluator",
    "run_rag_gate_offline",
]
