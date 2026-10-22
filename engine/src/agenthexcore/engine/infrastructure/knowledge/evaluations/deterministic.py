from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class DeterministicResult:
    context_precision: float = 0.0
    context_recall: float = 0.0
    answer_token_overlap: float = 0.0
    answer_bigram_f1: float = 0.0
    answer_length_ratio: float = 0.0
    context_coverage: float = 0.0
    redundancy_ratio: float = 0.0
    keyword_hit_rate: float = 0.0
    per_query: list[dict[str, Any]] = field(default_factory=list)


def _tokenize(text: str) -> list[str]:
    text = text.lower().strip()
    tokens = re.findall(r"[\w\u4e00-\u9fff]+", text)
    return [t for t in tokens if len(t) > 0]


def _bigrams(tokens: list[str]) -> list[tuple[str, str]]:
    if len(tokens) < 2:
        return []
    return [(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)]


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def _token_overlap(query: str, context: str) -> float:
    q_tokens = set(_tokenize(query))
    c_tokens = set(_tokenize(context))
    if not q_tokens:
        return 0.0
    return len(q_tokens & c_tokens) / len(q_tokens)


def _bigram_f1(predicted: str, reference: str) -> float:
    pred_tokens = _tokenize(predicted)
    ref_tokens = _tokenize(reference)
    if not pred_tokens or not ref_tokens:
        return 0.0
    pred_bigrams = _bigrams(pred_tokens)
    ref_bigrams = _bigrams(ref_tokens)
    if not pred_bigrams or not ref_bigrams:
        return _jaccard(set(pred_tokens), set(ref_tokens))
    ref_counts: dict[tuple[str, str], int] = {}
    for bg in ref_bigrams:
        ref_counts[bg] = ref_counts.get(bg, 0) + 1
    overlap = 0
    pred_counts: dict[tuple[str, str], int] = {}
    for bg in pred_bigrams:
        pred_counts[bg] = pred_counts.get(bg, 0) + 1
    for bg, cnt in pred_counts.items():
        overlap += min(cnt, ref_counts.get(bg, 0))
    precision = overlap / len(pred_bigrams) if pred_bigrams else 0.0
    recall = overlap / len(ref_bigrams) if ref_bigrams else 0.0
    if precision + recall == 0:
        return 0.0
    return round(2 * precision * recall / (precision + recall), 4)


def _context_redundancy(chunks: list[str]) -> float:
    if len(chunks) < 2:
        return 0.0
    overlaps: list[float] = []
    token_sets = [set(_tokenize(c)) for c in chunks]
    for i in range(len(token_sets)):
        for j in range(i + 1, len(token_sets)):
            if token_sets[i] and token_sets[j]:
                overlaps.append(_jaccard(token_sets[i], token_sets[j]))
    if not overlaps:
        return 0.0
    return round(sum(overlaps) / len(overlaps), 4)


def evaluate_deterministic(
    *,
    query: str,
    answer: str,
    expected_answer: str,
    retrieved_chunks: list[str],
    expected_chunk_ids: list[str] | None = None,
    retrieved_chunk_ids: list[str] | None = None,
    expected_keywords: list[str] | None = None,
) -> dict[str, float]:
    result: dict[str, float] = {}

    context_text = "\n".join(retrieved_chunks)

    result["context_coverage"] = round(_token_overlap(query, context_text), 4)

    if expected_answer:
        predicted_tokens = set(_tokenize(answer))
        expected_tokens = set(_tokenize(expected_answer))
        if expected_tokens:
            result["answer_token_overlap"] = round(
                len(predicted_tokens & expected_tokens) / len(expected_tokens), 4
            )
        result["answer_bigram_f1"] = _bigram_f1(answer, expected_answer)
        if expected_tokens:
            result["answer_length_ratio"] = round(
                len(predicted_tokens) / max(len(expected_tokens), 1), 4
            )

    result["redundancy_ratio"] = _context_redundancy(retrieved_chunks)

    if expected_keywords:
        hits = sum(1 for kw in expected_keywords if kw.lower() in context_text.lower())
        result["keyword_hit_rate"] = round(hits / max(len(expected_keywords), 1), 4)

    if expected_chunk_ids and retrieved_chunk_ids:
        exp = set(expected_chunk_ids)
        ret = set(retrieved_chunk_ids)
        if ret:
            result["context_precision"] = round(len(exp & ret) / len(ret), 4)
        if exp:
            result["context_recall"] = round(len(exp & ret) / len(exp), 4)

    return result


def summarize_deterministic(results: list[dict[str, float]]) -> dict[str, float]:
    if not results:
        return {}
    keys = list(results[0].keys())
    summary: dict[str, float] = {}
    for k in keys:
        vals = [r[k] for r in results if k in r]
        if vals:
            summary[k] = round(sum(vals) / len(vals), 4)
    summary["query_count"] = float(len(results))
    return summary
