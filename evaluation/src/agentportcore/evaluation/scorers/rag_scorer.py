"""RAG 质量专项 scorer：官方优先（ragas），降级到同口径 LLM-judge。

从 ``context`` 读取 question / contexts / answer（可选 ground_truth），构造
单样本 ragas dataset，取 faithfulness / answer_relevancy / context_precision
（有 ground_truth 时含 context_recall）的加权均值。

ragas 未安装、字段缺失或调用失败时，降级到 ``llm_judge`` 的 rag_quality
rubric，保证离线零依赖测试全绿。同一 ``rag_quality`` slug 在注册表中只保留
一个 scorer 实例（专项覆盖 judge），不允许新旧两套并存。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping

from agentportcore.evaluation.config import resolve_llm_config
from agentportcore.evaluation.scorers.base import ScoreContext, make_numeric_scorer
from agentportcore.evaluation.scorers.llm_judge import build_llm_judge_scorer

logger = logging.getLogger(__name__)

_RAG_WEIGHTS: dict[str, float] = {
    "faithfulness": 0.35,
    "answer_relevancy": 0.25,
    "context_precision": 0.20,
    "context_recall": 0.20,
}


def _rag_fields(context: Mapping) -> dict[str, Any] | None:
    ctx = dict(context or {})
    question = ctx.get("question") or ctx.get("input")
    contexts = ctx.get("contexts") or ctx.get("retrieved_contexts")
    answer = ctx.get("answer")
    ground_truth = ctx.get("ground_truth") or ctx.get("expected")
    if not (question and contexts and answer):
        return None
    if not isinstance(contexts, list):
        contexts = [contexts]
    return {
        "question": str(question),
        "contexts": [str(c) for c in contexts],
        "answer": str(answer),
        "ground_truth": str(ground_truth) if ground_truth else None,
    }


def _run_ragas(fields: dict[str, Any]) -> float | None:
    try:
        from datasets import Dataset
        from ragas import evaluate
        from ragas.metrics import (
            answer_relevancy,
            context_precision,
            context_recall,
            faithfulness,
        )
    except ImportError:
        return None

    cfg = resolve_llm_config()
    if not cfg.available:
        return None
    os.environ.setdefault("OPENAI_API_KEY", cfg.api_key)
    os.environ.setdefault("OPENAI_BASE_URL", cfg.base_url)
    os.environ.setdefault("OPENAI_MODEL", cfg.model)

    data: dict[str, list[Any]] = {
        "question": [fields["question"]],
        "answer": [fields["answer"]],
        "contexts": [fields["contexts"]],
    }
    metrics = [faithfulness, answer_relevancy, context_precision]
    if fields.get("ground_truth"):
        data["ground_truth"] = [fields["ground_truth"]]
        metrics.append(context_recall)

    try:
        result = evaluate(Dataset.from_dict(data), metrics=metrics, raise_exceptions=False)
    except Exception:  # noqa: BLE001 - best-effort，失败降级
        logger.warning("[rag_scorer] ragas evaluate failed", exc_info=True)
        return None

    scores: dict[str, float] = {}
    for metric in metrics:
        name = getattr(metric, "name", None) or str(metric)
        val = None
        if isinstance(result, Mapping):
            val = result.get(name)
        if val is None and hasattr(result, name):
            val = getattr(result, name)
        if val is None:
            try:
                val = result[name]  # type: ignore[index]
            except Exception:
                val = None
        if val is None:
            continue
        try:
            scores[name] = float(val)
        except (TypeError, ValueError):
            continue

    if not scores:
        return None
    total_weight = sum(_RAG_WEIGHTS.get(name, 0.0) for name in scores)
    if total_weight <= 0:
        return sum(scores.values()) / len(scores)
    return sum(scores[name] * _RAG_WEIGHTS.get(name, 0.0) for name in scores) / total_weight


def _rag_score(output: Any, expected: Any, context: ScoreContext | None) -> float | None:
    if resolve_llm_config().available:
        fields = _rag_fields(context or {})
        if fields:
            value = _run_ragas(fields)
            if value is not None:
                return value
    fallback = build_llm_judge_scorer("rag_quality").fn
    return fallback(output, expected, context)


def build_rag_scorer():
    return make_numeric_scorer(
        "rag_quality", _rag_score, source="ragas", description="ragas RAG quality (fallback: llm_judge)"
    )


__all__ = ["build_rag_scorer"]