from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class RouterDecision:
    strategy: str
    reason: str
    reranker_enabled: bool = False


@dataclass
class RouterSignals:
    is_code: bool = False
    is_entity_rich: bool = False
    is_factual: bool = False
    is_short: bool = False
    is_long: bool = False
    char_len: int = 0
    word_count: int = 0

    def as_list(self) -> list[str]:
        out: list[str] = []
        if self.is_code:
            out.append("code")
        if self.is_entity_rich:
            out.append("entity-rich")
        if self.is_factual:
            out.append("factual")
        if self.is_short:
            out.append("short")
        if self.is_long:
            out.append("long")
        return out


class RouterBackend(ABC):
    @abstractmethod
    def analyze(self, query: str) -> RouterSignals: ...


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
    re.compile(
        r"^\s*(what|who|when|where|why|how|is|are|does|did|can|could|should|must)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\d+\s*(years?|months?|days?|hours?|minutes?|%|percent)", re.IGNORECASE),
    re.compile(
        r"(?:first|last|largest|smallest|highest|lowest|best|worst|top|bottom)\b",
        re.IGNORECASE,
    ),
]

_LONG_QUERY_THRESHOLD = 80
_SHORT_QUERY_THRESHOLD = 8
_ENTITY_COUNT_THRESHOLD = 2


def _count_matches(patterns: list[re.Pattern], text: str) -> int:
    total = 0
    for p in patterns:
        total += len(p.findall(text))
    return total


class RegexRouterBackend(RouterBackend):
    def analyze(self, query: str) -> RouterSignals:
        q = query.strip()
        if not q:
            return RouterSignals(char_len=0, word_count=0)

        code_hits = _count_matches(_CODE_PATTERNS, q)
        entity_hits = _count_matches(_ENTITY_PATTERNS, q)
        factual_hits = _count_matches(_FACTUAL_PATTERNS, q)
        char_len = len(q)
        word_count = len(q.split())

        return RouterSignals(
            is_code=code_hits > 0,
            is_entity_rich=entity_hits >= _ENTITY_COUNT_THRESHOLD,
            is_factual=factual_hits > 0,
            is_short=char_len < _SHORT_QUERY_THRESHOLD,
            is_long=char_len > _LONG_QUERY_THRESHOLD,
            char_len=char_len,
            word_count=word_count,
        )


class BERTRouterBackend(RouterBackend):
    """Optional high-precision backend using a BERT text-classification model.

    Requires `transformers` to be installed. Falls back silently to RegexRouterBackend
    when the model or dependency is unavailable.
    """

    def __init__(self, model_name: str = "distilbert-base-uncased-finetuned-sst-2-english") -> None:
        self._model_name = model_name
        self._pipeline = None
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        try:
            from transformers import pipeline  # type: ignore

            self._pipeline = pipeline(
                "text-classification",
                model=self._model_name,
                truncation=True,
                max_length=256,
            )
        except Exception:
            self._pipeline = None
        self._loaded = True

    def analyze(self, query: str) -> RouterSignals:
        fallback = RegexRouterBackend().analyze(query)
        self._load()
        if self._pipeline is None:
            return fallback

        char_len = len(query.strip())
        word_count = len(query.split())
        signals = RouterSignals(char_len=char_len, word_count=word_count)
        try:
            results = self._pipeline(query[:512])
            labels = {r.get("label", "").lower() for r in results}
            if "entity" in labels or "person" in labels or "org" in labels:
                signals.is_entity_rich = True
            if "question" in labels or "factual" in labels:
                signals.is_factual = True
            if char_len < _SHORT_QUERY_THRESHOLD:
                signals.is_short = True
            elif char_len > _LONG_QUERY_THRESHOLD:
                signals.is_long = True
            signals.is_code = fallback.is_code
        except Exception:
            return fallback
        return signals


_default_backend: RouterBackend = RegexRouterBackend()


def set_router_backend(backend: RouterBackend) -> None:
    global _default_backend
    _default_backend = backend


def _resolve_backend(name: str | None = None) -> RouterBackend:
    if name is None:
        return _default_backend
    name_lc = name.lower()
    if name_lc in ("regex", "pattern"):
        return RegexRouterBackend()
    if name_lc in ("bert", "transformer", "classifier"):
        return BERTRouterBackend()
    return _default_backend


def route_query(
    query: str,
    *,
    available_strategies: list[str] | None = None,
    kb_has_graph: bool = False,
    kb_has_parent_child: bool = False,
    default_strategy: str = "hybrid_rerank",
    backend: RouterBackend | str | None = None,
) -> RouterDecision:
    q = query.strip()
    if not q:
        return RouterDecision(strategy=default_strategy, reason="empty query")

    if isinstance(backend, str):
        resolved_backend: RouterBackend = _resolve_backend(backend)
    elif backend is not None:
        resolved_backend = backend
    else:
        resolved_backend = _default_backend

    sig = resolved_backend.analyze(q)
    signals = sig.as_list()
    char_len = sig.char_len
    word_count = sig.word_count

    if signals == ["short"]:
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
            reason="entity/factual query with graph KB → hybrid_graph",
        )

    if kb_has_parent_child and char_len > _SHORT_QUERY_THRESHOLD:
        return RouterDecision(
            strategy="hybrid_rerank",
            reranker_enabled=True,
            reason="parent-child KB with substantive query → hybrid_rerank",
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
    backend: RouterBackend | str | None = None,
) -> tuple[str, bool]:
    if strategy is not None and strategy not in ("auto", "router"):
        return strategy, reranker_enabled

    decision = route_query(
        query,
        kb_has_graph=kb_has_graph,
        kb_has_parent_child=kb_has_parent_child,
        backend=backend,
    )
    return decision.strategy, reranker_enabled or decision.reranker_enabled
