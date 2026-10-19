from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class RouterDecision:
    strategy: str
    reason: str
    reranker_enabled: bool = False


_CODE_PATTERNS = [
    re.compile(r"```[\s\S]*?```", re.MULTILINE),
    re.compile(r"(?:function|def|class|return|import|export|const|let|var)\s+\w+"),
    re.compile(r"[{};]\s*$", re.MULTILINE),
]

_ENTITY_PATTERNS = [
    re.compile(r"[A-Z][a-z]+(?:[A-Z][a-z]+)+"),
    re.compile(r"\b[A-Z]{2,}\b"),
    re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}"),
    re.compile(r"v\d+\.\d+"),
]

_FACTUAL_PATTERNS = [
    re.compile(r"^\s*(what|who|when|where|why|how|is|are|does|did|can|could|should|must)\b", re.IGNORECASE),
    re.compile(r"\d+\s*(years?|months?|days?|hours?|minutes?|%|percent)", re.IGNORECASE),
    re.compile(r"(?:first|last|largest|smallest|highest|lowest|best|worst|top|bottom)\b", re.IGNORECASE),
]

_LONG_QUERY_THRESHOLD = 80
_SHORT_QUERY_THRESHOLD = 8
_ENTITY_COUNT_THRESHOLD = 2


def _count_matches(patterns: list[re.Pattern], text: str) -> int:
    total = 0
    for p in patterns:
        total += len(p.findall(text))
    return total


def route_query(
    query: str,
    *,
    available_strategies: list[str] | None = None,
    kb_has_graph: bool = False,
    kb_has_parent_child: bool = False,
    default_strategy: str = "hybrid_rerank",
) -> RouterDecision:
    q = query.strip()
    if not q:
        return RouterDecision(strategy=default_strategy, reason="empty query")

    code_hits = _count_matches(_CODE_PATTERNS, q)
    entity_hits = _count_matches(_ENTITY_PATTERNS, q)
    factual_hits = _count_matches(_FACTUAL_PATTERNS, q)
    char_len = len(q)
    word_count = len(q.split())

    signals: list[str] = []

    if code_hits > 0:
        signals.append("code")
    if entity_hits >= _ENTITY_COUNT_THRESHOLD:
        signals.append("entity-rich")
    if factual_hits > 0:
        signals.append("factual")
    if char_len < _SHORT_QUERY_THRESHOLD:
        signals.append("short")
    elif char_len > _LONG_QUERY_THRESHOLD:
        signals.append("long")

    if set(signals) == {"short"}:
        return RouterDecision(
            strategy="vector",
            reason=f"short query ({char_len} chars), dense-only optimal",
        )

    if "code" in signals or ("entity-rich" in signals and "factual" in signals):
        return RouterDecision(
            strategy="bm25",
            reason=f"{'code' if 'code' in signals else 'entity+factual'} query, BM25 lexical match preferred",
        )

    if kb_has_graph and ("entity-rich" in signals or "factual" in signals):
        return RouterDecision(
            strategy="hybrid_graph",
            reason=f"entity/factual query with graph KB → hybrid_graph",
        )

    if kb_has_parent_child and char_len > _SHORT_QUERY_THRESHOLD:
        return RouterDecision(
            strategy="hybrid_rerank",
            reranker_enabled=True,
            reason=f"parent-child KB with substantive query → hybrid_rerank",
        )

    if "long" in signals or word_count > 15:
        return RouterDecision(
            strategy="hybrid_rerank",
            reranker_enabled=True,
            reason=f"long query ({char_len} chars, {word_count} words) → hybrid_rerank",
        )

    return RouterDecision(
        strategy=default_strategy,
        reason=f"default routing ({', '.join(signals) if signals else 'no strong signals'})",
    )


def apply_router_to_search_params(
    query: str,
    strategy: str | None,
    *,
    reranker_enabled: bool = False,
    kb_has_graph: bool = False,
    kb_has_parent_child: bool = False,
) -> tuple[str, bool]:
    if strategy is not None and strategy not in ("auto", "router"):
        return strategy, reranker_enabled

    decision = route_query(
        query,
        kb_has_graph=kb_has_graph,
        kb_has_parent_child=kb_has_parent_child,
    )
    return decision.strategy, reranker_enabled or decision.reranker_enabled