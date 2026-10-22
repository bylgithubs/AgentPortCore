from __future__ import annotations

import asyncio
from agenthexcore.engine.infrastructure.asyncio_utils import safe_create_task
import time
from typing import Any

from agenthexcore.engine.config.settings import get_settings
from agenthexcore.engine.domain.ports.knowledge_base import SearchResult
from agenthexcore.engine.infrastructure.knowledge.graph.retriever import graph_retrieve
from agenthexcore.engine.infrastructure.knowledge.retrieval.dense_retriever import dense_retrieve
from agenthexcore.engine.infrastructure.knowledge.retrieval.rrf_fusion import rrf_fuse
from agenthexcore.engine.infrastructure.knowledge.retrieval.sparse_retriever import sparse_retrieve
from agenthexcore.engine.infrastructure.knowledge.retrieval.trgm_retriever import trgm_retrieve
from loguru import logger

from agenthexcore.engine.infrastructure.observability.otel_tracer import traced


def _sla_incr(name: str, labels: dict[str, str] | None = None) -> None:
    try:
        from agenthexcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        _kb_metrics.incr(name, labels=labels)
    except Exception:
        pass


def _sla_observe(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    try:
        from agenthexcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        _kb_metrics.observe(name, value, labels=labels)
    except Exception:
        pass


def _sla_gauge(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    try:
        from agenthexcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        _kb_metrics.set_gauge(name, value, labels=labels)
    except Exception:
        pass


def _update_cache_hit_ratio() -> None:
    try:
        from agenthexcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        hits = _kb_metrics.get_counter("knowledge_cache_hit_total")
        misses = _kb_metrics.get_counter("knowledge_cache_miss_total")
        total = hits + misses
        ratio = (hits / total) if total > 0 else 0.0
        _kb_metrics.set_gauge("knowledge_cache_hit_ratio", ratio)
    except Exception:
        pass


def _circuit_call(stage: str, coro_factory: Any) -> Any:
    from agenthexcore.engine.config.settings import get_settings as _gs

    s = _gs()
    if not s.knowledge_circuit_breaker_enabled:
        return coro_factory()

    try:
        from agenthexcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitOpenError,
            CircuitState,
            get_circuit_breaker,
        )

        cb_redis = s.redis_url if getattr(s, "knowledge_cb_redis_sync", False) else None
        cb = get_circuit_breaker(
            stage,
            failure_threshold=s.knowledge_cb_failure_threshold,
            recovery_timeout=float(s.knowledge_cb_recovery_seconds),
            redis_url=cb_redis,
        )
        try:
            state = cb.state
            state_val = {CircuitState.CLOSED: 0.0, CircuitState.HALF_OPEN: 0.5, CircuitState.OPEN: 1.0}.get(state, -1.0)
            _sla_gauge("knowledge_circuit_state", state_val, labels={"stage": stage})
        except Exception:
            pass
        return cb.call(coro_factory)
    except CircuitOpenError:
        logger.warning(f"{stage} circuit open, skipping")
        _sla_incr("knowledge_circuit_breaker_open_total", labels={"stage": stage})
        return None
    except Exception:
        return coro_factory()


@traced("retrieval._parallel_recall", attr_keys=("kb_ids", "top_k",))
async def _parallel_recall(
    *,
    kb_ids: list[str],
    query: str,
    uid: str,
    use_vector: bool,
    use_bm25: bool,
    use_graph: bool,
    use_trgm: bool,
    dense_top_k: int,
    sparse_top_k: int,
    filters: dict[str, Any] | None,
    embedding_model: str,
    embedding_dim: int,
    kb_embedding_models: dict[str, str] | None = None,
) -> tuple[list[Any], list[Any], list[Any], list[Any]]:
    s = get_settings()
    tasks: list[asyncio.Task[Any]] = []

    if use_vector:
        tasks.append(
            safe_create_task(
                _timed_recall(
                    "dense",
                    _circuit_call(
                        "dense",
                        lambda: dense_retrieve(
                            kb_ids,
                            query,
                            uid=uid,
                            top_k=dense_top_k,
                            filters=filters,
                            embedding_model=embedding_model,
                            embedding_dim=embedding_dim,
                            kb_embedding_models=kb_embedding_models,
                        ),
                    ),
                )
            )
        )
    else:
        tasks.append(safe_create_task(_no_recall("dense")))

    if use_bm25 and s.knowledge_sparse_retriever_enabled:
        tasks.append(
            safe_create_task(
                _timed_recall(
                    "sparse",
                    _circuit_call(
                        "sparse",
                        lambda: sparse_retrieve(
                            kb_ids,
                            query,
                            uid=uid,
                            top_k=sparse_top_k,
                            filters=filters,
                        ),
                    ),
                )
            )
        )
    else:
        tasks.append(safe_create_task(_no_recall("sparse")))

    if use_graph and s.knowledge_graph_retriever_enabled:
        tasks.append(
            safe_create_task(
                _timed_recall(
                    "graph",
                    _circuit_call(
                        "graph",
                        lambda: graph_retrieve(
                            kb_ids,
                            query,
                            uid=uid,
                            top_k=20,
                        ),
                    ),
                )
            )
        )
    else:
        tasks.append(safe_create_task(_no_recall("graph")))

    if use_trgm and s.knowledge_trgm_retriever_enabled:
        tasks.append(
            safe_create_task(
                _timed_recall(
                    "trgm",
                    _circuit_call(
                        "trgm",
                        lambda: trgm_retrieve(
                            kb_ids,
                            query,
                            uid=uid,
                            top_k=sparse_top_k,
                            filters=filters,
                        ),
                    ),
                )
            )
        )
    else:
        tasks.append(safe_create_task(_no_recall("trgm")))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    dense_hits, sparse_hits, graph_hits, trgm_hits = [], [], [], []

    for stage, res in zip(("dense", "sparse", "graph", "trgm"), results, strict=False):
        if isinstance(res, Exception):
            logger.warning(f"{stage} retrieval failed: {res}")
            _sla_incr("knowledge_search_degraded", labels={"reason": f"{stage}_failed"})
        elif res is None:
            _sla_incr("knowledge_search_degraded", labels={"reason": f"{stage}_circuit_open"})
        else:
            hits, latency_ms = res
            _sla_observe(
                "knowledge_search_latency_ms",
                latency_ms,
                labels={"stage": stage},
            )
            if stage == "dense":
                dense_hits = hits
            elif stage == "sparse":
                sparse_hits = hits
            elif stage == "graph":
                graph_hits = hits
            else:
                trgm_hits = hits

    return dense_hits, sparse_hits, graph_hits, trgm_hits


@traced("retrieval._timed_recall")
async def _timed_recall(stage: str, coro: Any, timeout_s: float = 8.0) -> tuple[list[Any], float]:
    _t = time.perf_counter()
    try:
        hits = await asyncio.wait_for(coro, timeout=timeout_s)
    except TimeoutError:
        elapsed = (time.perf_counter() - _t) * 1000
        logger.warning(f"{stage} retrieval timed out after {elapsed:.0f}ms")
        _sla_incr("knowledge_search_timeout", labels={"stage": stage})
        return [], elapsed
    except Exception:
        elapsed = (time.perf_counter() - _t) * 1000
        return [], elapsed
    return hits, (time.perf_counter() - _t) * 1000


async def _no_recall(stage: str) -> tuple[list[Any], float]:
    return [], 0.0


def _hit_to_search_result(
    hit: Any,
    *,
    source: str,
    dense_score: float | None = None,
    sparse_score: float | None = None,
    graph_score: float | None = None,
    trgm_score: float | None = None,
    rrf_score: float | None = None,
    final_score: float | None = None,
) -> SearchResult:
    return SearchResult(
        chunk_id=hit.chunk_id,
        content=hit.content,
        kb_id=getattr(hit, "kb_id", None),
        uid=getattr(hit, "uid", None),
        file_id=getattr(hit, "file_id", None),
        metadata=getattr(hit, "metadata", None) or {},
        dense_score=dense_score,
        sparse_score=sparse_score,
        graph_score=graph_score,
        trgm_score=trgm_score,
        rrf_score=rrf_score,
        final_score=final_score,
        source=source,
    )


def _normalize_final_scores(results: list[SearchResult]) -> list[SearchResult]:
    scores = [r.final_score for r in results if r.final_score is not None]
    if not scores:
        return results
    min_s, max_s = min(scores), max(scores)
    span = max_s - min_s
    out: list[SearchResult] = []
    for r in results:
        if r.final_score is None:
            out.append(r)
            continue
        new_score = 1.0 if span < 1e-09 else round((r.final_score - min_s) / span, 4)
        r.final_score = new_score
        out.append(r)
    return out


def _apply_temporal_authority_rerank(results: list[SearchResult]) -> list[SearchResult]:
    try:
        from agenthexcore.engine.config.settings import get_settings

        s = get_settings()
        temporal_enabled = getattr(s, "kb_temporal_rerank_enabled", False)
        authority_enabled = getattr(s, "kb_authority_rerank_enabled", False)
        if not temporal_enabled and not authority_enabled:
            return results
    except Exception:
        return results

    import datetime as _dt
    import math

    def _temporal_weight(r: SearchResult) -> float:
        meta = r.metadata or {}
        freshness = meta.get("freshness_score")
        if freshness is not None:
            try:
                f = float(freshness)
                if 0.0 <= f <= 1.0:
                    return 0.5 + 0.5 * f
            except (ValueError, TypeError):
                pass

        updated_at = meta.get("updated_at") or meta.get("created_at")
        if updated_at is None:
            return 0.8
        try:
            if isinstance(updated_at, str):
                ts = _dt.datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
            else:
                ts = updated_at
            age_days = (_dt.datetime.now(_dt.timezone.utc) - ts.astimezone(_dt.timezone.utc)).total_seconds() / 86400.0
            return 1.0 / (1.0 + age_days / 30.0)
        except Exception:
            return 0.8

    def _authority_weight(r: SearchResult) -> float:
        meta = r.metadata or {}
        authority = meta.get("authority_score") or meta.get("source_quality")
        if authority is not None:
            try:
                a = float(authority)
                return max(0.5, min(1.5, a))
            except (ValueError, TypeError):
                pass

        source_domain = meta.get("source_domain") or meta.get("domain", "")
        if source_domain:
            high_authority = ("github.com", "arxiv.org", "wikipedia.org", "docs.python.org", "docs.langchain.com", "python.org")
            if any(d in source_domain.lower() for d in high_authority):
                return 1.3
            low_authority = ("blogspot.com", "medium.com/@", "tumblr.com")
            if any(d in source_domain.lower() for d in low_authority):
                return 0.85
        return 1.0

    adjusted: list[tuple[float, SearchResult]] = []
    for r in results:
        base = r.final_score if r.final_score is not None else 0.5
        w = 1.0
        if temporal_enabled:
            w *= _temporal_weight(r)
        if authority_enabled:
            w *= _authority_weight(r)
        adjusted.append((base * w, r))

    adjusted.sort(key=lambda x: x[0], reverse=True)
    for new_rank, (_, r) in enumerate(adjusted):
        r.final_score = float(adjusted[new_rank][0]) if adjusted else r.final_score

    return [r for _, r in adjusted]


async def _resolve_parent_chunks(
    results: list[SearchResult],
    *,
    uid: str,
) -> list[SearchResult]:
    from agenthexcore.engine.infrastructure.postgres.database import db_manager
    from agenthexcore.engine.infrastructure.postgres.models import KnowledgeChunk

    child_chunk_ids = [r.chunk_id for r in results]
    if not child_chunk_ids:
        return results

    set(child_chunk_ids)
    {r.chunk_id: r for r in results}
    parent_content_map: dict[str, str] = {}

    try:
        async with db_manager.read_session() as db:
            from sqlalchemy import select

            parent_ids_stmt = select(KnowledgeChunk.id, KnowledgeChunk.parent_chunk_id).where(
                KnowledgeChunk.id.in_(child_chunk_ids),
                KnowledgeChunk.parent_chunk_id.isnot(None),
            )
            parent_ids_rows = (await db.execute(parent_ids_stmt)).all()
            parent_ids = list({row[1] for row in parent_ids_rows if row[1]})

            if parent_ids:
                parents_stmt = select(KnowledgeChunk.id, KnowledgeChunk.content).where(
                    KnowledgeChunk.id.in_(parent_ids),
                    KnowledgeChunk.uid == uid,
                )
                for pid, pcontent in (await db.execute(parents_stmt)).all():
                    parent_content_map[pid] = pcontent
    except Exception as exc:
        logger.warning(f"parent-child resolution failed: {exc}")
        return results

    if not parent_content_map:
        return results

    child_to_parent: dict[str, str] = {}
    for cid, pid in parent_ids_rows:
        if pid in parent_content_map:
            child_to_parent[cid] = pid

    enriched: list[SearchResult] = []
    for r in results:
        pcontent = child_to_parent.get(r.chunk_id)
        if pcontent:
            enriched.append(
                SearchResult(
                    chunk_id=r.chunk_id,
                    content=parent_content_map[pcontent],
                    kb_id=r.kb_id,
                    uid=r.uid,
                    file_id=r.file_id,
                    metadata={**r.metadata, "child_chunk_id": r.chunk_id, "parent_expanded": True},
                    dense_score=r.dense_score,
                    sparse_score=r.sparse_score,
                    graph_score=r.graph_score,
                    trgm_score=r.trgm_score,
                    rrf_score=r.rrf_score,
                    final_score=r.final_score,
                    source=f"{r.source}_parent_expanded",
                )
            )
        else:
            enriched.append(r)
    return enriched


@traced("retrieval.hybrid_search", attr_keys=("query", "kb_ids",))
async def hybrid_search(
    kb_ids: list[str],
    query: str,
    *,
    uid: str,
    top_k: int = 10,
    strategy: str = "hybrid_rerank",
    reranker_enabled: bool = False,
    embedding_model: str | None = None,
    embedding_dim: int | None = None,
    bm25_weight: float | None = None,
    vector_weight: float | None = None,
    rrf_k: int | None = None,
    filters: dict[str, Any] | None = None,
) -> list[SearchResult]:
    from agenthexcore.engine.infrastructure.knowledge.cache import (
        cache_enabled,
        get_cache,
        make_cache_key,
    )
    from agenthexcore.engine.infrastructure.knowledge.retrieval.query_router import apply_router_to_search_params

    settings = get_settings()

    kb_has_parent_child = False
    kb_embedding_models: dict[str, str] = {}
    try:
        from agenthexcore.engine.infrastructure.postgres.database import db_manager
        from agenthexcore.engine.infrastructure.postgres.models import KnowledgeBase as _KB

        async with db_manager.read_session(uid=uid) as _db:
            _result = await _db.execute(
                select(_KB.chunking_strategy, _KB.embedding_model, _KB.id).where(
                    _KB.id.in_(kb_ids), _KB.uid == uid, ~_KB.is_deleted
                )
            )
            for row in _result.all():
                _strategy, _emb_model, _kid = row
                if _strategy == "parent_child":
                    kb_has_parent_child = True
                if _emb_model:
                    kb_embedding_models[_kid] = _emb_model
    except Exception:
        kb_has_parent_child = False

    resolved_reranker = reranker_enabled

    if strategy in ("auto", "router"):
        resolved_strategy, resolved_reranker = apply_router_to_search_params(
            query,
            None,
            reranker_enabled=reranker_enabled,
            kb_has_graph=settings.knowledge_graph_retriever_enabled,
            kb_has_parent_child=kb_has_parent_child,
            backend=settings.knowledge_query_router_backend,
        )
        _sla_incr("knowledge_search_routed", labels={"route": resolved_strategy})
    else:
        resolved_strategy = strategy

    sorted_kb_ids = sorted(kb_ids)
    _kb_tag = sorted_kb_ids[0] if len(sorted_kb_ids) == 1 else ",".join(sorted_kb_ids[:2])
    _primary_kb = sorted_kb_ids[0] if len(sorted_kb_ids) == 1 else None
    cache_key = make_cache_key(
        "kb",
        _kb_tag,
        "search",
        query.lower().strip(),
        resolved_strategy,
        top_k,
        str(filters or {}),
        kb_id=_primary_kb,
    )

    if cache_enabled():
        try:
            cached = await get_cache().get(cache_key)
            if cached is not None and isinstance(cached, list):
                _sla_incr("knowledge_cache_hit_total")
                _update_cache_hit_ratio()
                return [SearchResult(**r) if isinstance(r, dict) else r for r in cached]
            _sla_incr("knowledge_cache_miss_total")
            _update_cache_hit_ratio()
        except Exception:
            pass

    settings = get_settings()
    resolved_embedding_model = (
        embedding_model
        or (next(iter(kb_embedding_models.values()), None) if len(kb_embedding_models) == 1 else None)
        or settings.knowledge_default_embedding_model
    )
    resolved_embedding_dim = embedding_dim or settings.knowledge_default_embedding_dim
    dense_top_k = settings.knowledge_dense_recall_top_k
    sparse_top_k = settings.knowledge_sparse_recall_top_k
    rerank_top_k = settings.knowledge_rerank_top_k

    resolved_bm25_w = bm25_weight if bm25_weight is not None else settings.knowledge_bm25_weight
    resolved_vector_w = vector_weight if vector_weight is not None else settings.knowledge_vector_weight
    resolved_graph_w = settings.knowledge_graph_weight
    resolved_trgm_w = settings.knowledge_trgm_weight
    resolved_rrf_k = rrf_k if rrf_k is not None else settings.knowledge_rrf_k

    if settings.knowledge_adaptive_weights:
        try:
            from agenthexcore.engine.infrastructure.knowledge.retrieval.query_router import route_query

            _hint = route_query(
                query,
                default_strategy=resolved_strategy,
                backend=settings.knowledge_query_router_backend,
            )
            _signals = _hint.reason
            if "entity-rich" in _signals or "factual" in _signals:
                resolved_graph_w = max(resolved_graph_w, 0.25)
                resolved_vector_w = max(resolved_vector_w, 0.65)
            if "code" in _signals:
                resolved_bm25_w = max(resolved_bm25_w, 0.55)
            if "short" in _signals:
                resolved_vector_w = min(resolved_vector_w + 0.1, 0.8)
        except Exception:
            pass

    _sla_incr("knowledge_search_total", labels={"resolved_strategy": resolved_strategy})
    _total_start = time.perf_counter()

    _kb_span = None
    try:
        from agenthexcore.engine.infrastructure.observability.otel_tracer import tracer as _kb_tracer

        _kb_span = _kb_tracer.start_span(
            f"knowledge.search.{resolved_strategy}",
            attrs={
                "kb_ids": ",".join(kb_ids[:3]),
                "uid": uid,
                "top_k": top_k,
                "query_len": len(query),
                "cache_hit": False,
            },
        )
    except Exception:
        pass

    use_vector = resolved_strategy in ("vector", "hybrid", "hybrid_rerank", "hybrid_graph")
    use_bm25 = resolved_strategy in ("bm25", "hybrid", "hybrid_rerank", "hybrid_graph")
    use_graph = resolved_strategy in ("graph", "hybrid_graph")
    use_trgm = resolved_strategy in ("hybrid", "hybrid_rerank", "hybrid_graph")

    dense_hits, sparse_hits, graph_hits, trgm_hits = await _parallel_recall(
         kb_ids=kb_ids,
         query=query,
         uid=uid,
         use_vector=use_vector,
         use_bm25=use_bm25,
         use_graph=use_graph,
         use_trgm=use_trgm,
         dense_top_k=dense_top_k,
         sparse_top_k=sparse_top_k,
         filters=filters,
         embedding_model=resolved_embedding_model,
         embedding_dim=resolved_embedding_dim,
         kb_embedding_models=kb_embedding_models if kb_embedding_models else None,
     )

    if resolved_strategy == "vector":
        final_results = [
            _hit_to_search_result(h, source="dense", dense_score=h.score, final_score=h.score)
            for h in dense_hits[:top_k]
        ]
    elif resolved_strategy == "bm25":
        final_results = [
            _hit_to_search_result(h, source="sparse", sparse_score=h.score, final_score=h.score)
            for h in sparse_hits[:top_k]
        ]
    elif resolved_strategy == "graph":
        final_results = [
            _hit_to_search_result(h, source="graph", graph_score=h.score, final_score=h.score)
            for h in graph_hits[:top_k]
        ]
    else:
        fused = rrf_fuse(
            dense_hits,
            sparse_hits,
            graph_hits=graph_hits if use_graph else None,
            trgm_hits=trgm_hits if use_trgm else None,
            k=resolved_rrf_k,
            dense_weight=resolved_vector_w,
            sparse_weight=resolved_bm25_w,
            graph_weight=resolved_graph_w if use_graph else 0.0,
            trgm_weight=resolved_trgm_w if use_trgm else 0.0,
        )

        if resolved_strategy == "hybrid":
            final_results = [
                _hit_to_search_result(
                    h,
                    source="hybrid_rrf",
                    dense_score=h.dense_score,
                    sparse_score=h.sparse_score,
                    graph_score=h.graph_score,
                    trgm_score=h.trgm_score,
                    rrf_score=h.rrf_score,
                    final_score=h.rrf_score,
                )
                for h in fused[:top_k]
            ]
        elif resolved_strategy == "hybrid_graph":
            final_results = [
                _hit_to_search_result(
                    h,
                    source="hybrid_graph_rrf",
                    dense_score=h.dense_score,
                    sparse_score=h.sparse_score,
                    graph_score=h.graph_score,
                    trgm_score=h.trgm_score,
                    rrf_score=h.rrf_score,
                    final_score=h.rrf_score,
                )
                for h in fused[:top_k]
            ]
        elif resolved_strategy == "hybrid_rerank" and resolved_reranker:
            from agenthexcore.engine.infrastructure.rerankers.factory import get_reranker_backend

            candidates_for_rerank = [
                {
                    "chunk_id": h.chunk_id,
                    "content": h.content,
                    "metadata": h.metadata,
                    "dense_score": h.dense_score,
                    "sparse_score": h.sparse_score,
                    "graph_score": h.graph_score,
                    "trgm_score": h.trgm_score,
                    "rrf_score": h.rrf_score,
                    "kb_id": h.kb_id,
                    "uid": h.uid,
                    "file_id": h.file_id,
                }
                for h in fused[:rerank_top_k]
            ]

            rerank_start = time.perf_counter()
            try:
                reranker = get_reranker_backend()
                reranked = await reranker.rerank(query, candidates_for_rerank, top_k=top_k)
                _sla_observe(
                    "knowledge_search_latency_ms",
                    (time.perf_counter() - rerank_start) * 1000,
                    labels={"stage": "rerank"},
                )
                final_results = [
                    _hit_to_search_result(
                        r,
                        source="hybrid_rerank",
                        dense_score=r.dense_score,
                        sparse_score=r.sparse_score,
                        graph_score=r.graph_score,
                        trgm_score=r.trgm_score,
                        rrf_score=r.rrf_score,
                        final_score=r.final_score,
                    )
                    for r in reranked
                ]
            except Exception as exc:
                logger.warning(f"reranking failed, falling back to RRF: {exc}")
                _sla_incr(
                    "knowledge_reranker_fallback_total",
                    labels={"reason": "rerank_failed"},
                )
                final_results = [
                    _hit_to_search_result(
                        h,
                        source="hybrid_rrf",
                        dense_score=h.dense_score,
                        sparse_score=h.sparse_score,
                        graph_score=h.graph_score,
                        trgm_score=h.trgm_score,
                        rrf_score=h.rrf_score,
                        final_score=h.rrf_score,
                    )
                    for h in fused[:top_k]
                ]
        else:
            final_results = [
                _hit_to_search_result(
                    h,
                    source="hybrid_rrf",
                    dense_score=h.dense_score,
                    sparse_score=h.sparse_score,
                    graph_score=h.graph_score,
                    trgm_score=h.trgm_score,
                    rrf_score=h.rrf_score,
                    final_score=h.rrf_score,
                )
                for h in fused[:top_k]
            ]

    _sla_observe(
        "knowledge_search_latency_ms",
        (time.perf_counter() - _total_start) * 1000,
        labels={"stage": "total", "resolved_strategy": resolved_strategy},
    )
    _sla_observe(
        "knowledge_search_result_count",
        float(len(final_results)),
        labels={"resolved_strategy": resolved_strategy},
    )

    final_results = _apply_temporal_authority_rerank(final_results)
    if kb_has_parent_child:
        final_results = await _resolve_parent_chunks(final_results, uid=uid)
    final_results = _normalize_final_scores(final_results)

    if _kb_span is not None:
        try:
            _kb_span.set_attr("result_count", len(final_results))
            _kb_span.set_attr("latency_ms", (time.perf_counter() - _total_start) * 1000)
            from agenthexcore.engine.infrastructure.observability.otel_tracer import tracer as _kb_tracer

            _kb_tracer.end_span(_kb_span)
        except Exception:
            pass

    if cache_enabled() and final_results:
        try:
            payload = [r.model_dump() if hasattr(r, "model_dump") else r.__dict__ for r in final_results]
            await get_cache().set(cache_key, payload, ttl=settings.knowledge_search_cache_ttl)
        except Exception:
            pass

    return final_results