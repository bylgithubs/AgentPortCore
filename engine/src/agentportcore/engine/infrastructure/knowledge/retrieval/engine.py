from __future__ import annotations

import asyncio
import time
from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.ports.knowledge_base import SearchResult
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from agentportcore.engine.infrastructure.knowledge.graph.retriever import graph_retrieve
from agentportcore.engine.infrastructure.knowledge.retrieval.dense_retriever import multi_backend_dense_retrieve
from agentportcore.engine.infrastructure.knowledge.retrieval.rrf_fusion import rrf_fuse
from agentportcore.engine.infrastructure.knowledge.retrieval.sparse_retriever import sparse_retrieve
from agentportcore.engine.infrastructure.knowledge.retrieval.trgm_retriever import trgm_retrieve
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger
from sqlalchemy import select


def _sla_incr(name: str, labels: dict[str, str] | None = None) -> None:
    try:
        from agentportcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        _kb_metrics.incr(name, labels=labels)
    except Exception:
        pass


def _sla_observe(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    try:
        from agentportcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        _kb_metrics.observe(name, value, labels=labels)
    except Exception:
        pass


def _sla_gauge(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    try:
        from agentportcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        _kb_metrics.set_gauge(name, value, labels=labels)
    except Exception:
        pass


def _update_cache_hit_ratio() -> None:
    try:
        from agentportcore.engine.infrastructure.knowledge import metrics as _kb_metrics

        hits = _kb_metrics.get_counter("knowledge_cache_hit_total")
        misses = _kb_metrics.get_counter("knowledge_cache_miss_total")
        total = hits + misses
        ratio = (hits / total) if total > 0 else 0.0
        _kb_metrics.set_gauge("knowledge_cache_hit_ratio", ratio)
    except Exception:
        pass


def _circuit_call(stage: str, coro_factory: Any) -> Any:
    from agentportcore.engine.config.settings import get_settings as _gs

    s = _gs()
    if not s.knowledge_circuit_breaker_enabled:
        return coro_factory()

    CircuitOpenError_Fallback = Exception

    try:
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitOpenError,
            CircuitState,
            get_circuit_breaker,
        )
        CircuitOpenError_Fallback = CircuitOpenError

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
    except CircuitOpenError_Fallback:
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
    extra_backends: list[dict[str, Any]] | None = None,
    multi_backend_rrf_k: int = 60,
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
                        lambda: multi_backend_dense_retrieve(
                            kb_ids,
                            query,
                            uid=uid,
                            top_k=dense_top_k,
                            filters=filters,
                            primary_model=embedding_model,
                            primary_dim=embedding_dim,
                            kb_embedding_models=kb_embedding_models,
                            extra_backends=extra_backends,
                            rrf_k=multi_backend_rrf_k,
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
        normalized = SearchResult(
            chunk_id=r.chunk_id,
            content=r.content,
            kb_id=r.kb_id,
            uid=r.uid,
            file_id=r.file_id,
            metadata=dict(r.metadata) if r.metadata else {},
            dense_score=r.dense_score,
            sparse_score=r.sparse_score,
            graph_score=r.graph_score,
            trgm_score=r.trgm_score,
            rrf_score=r.rrf_score,
            final_score=new_score,
            source=r.source,
        )
        out.append(normalized)
    return out


def _annotate_provenance(
    results: list[SearchResult],
    *,
    strategy: str,
    original_query: str,
    crag_resolved_query: str | None = None,
    crag_strategy: str | None = None,
    crag_entities: list[str] | None = None,
    expansion_applied: bool = False,
    hyde_applied: bool = False,
    use_vector: bool = True,
    use_bm25: bool = True,
    use_graph: bool = False,
    use_trgm: bool = True,
) -> list[SearchResult]:
    retrieval_strategies: list[str] = []
    if use_vector:
        retrieval_strategies.append("dense")
    if use_bm25:
        retrieval_strategies.append("sparse")
    if use_graph:
        retrieval_strategies.append("graph")
    if use_trgm:
        retrieval_strategies.append("trigram")
    if hyde_applied:
        retrieval_strategies.append("hyde")
    if expansion_applied:
        retrieval_strategies.append("query_expansion")
    if crag_resolved_query:
        retrieval_strategies.append("crag")

    provenance_payload: dict[str, Any] = {
        "retrieval_strategies": retrieval_strategies,
        "final_strategy": strategy,
        "score_breakdown": {
            "dense": use_vector,
            "sparse": use_bm25,
            "graph": use_graph,
            "trigram": use_trgm,
            "hyde": hyde_applied,
            "query_expansion": expansion_applied,
            "crag": crag_resolved_query is not None,
        },
        "resolved_query": crag_resolved_query or original_query,
        "original_query": original_query,
    }
    if crag_strategy:
        provenance_payload["crag_strategy"] = crag_strategy
    if crag_entities:
        provenance_payload["crag_entities"] = crag_entities

    annotated: list[SearchResult] = []
    for idx, r in enumerate(results):
        citation = f"[{idx + 1}]"
        enriched_metadata = dict(r.metadata) if r.metadata else {}
        enriched_metadata["_citation"] = citation
        enriched_metadata["_provenance"] = provenance_payload

        annotated.append(
            SearchResult(
                chunk_id=r.chunk_id,
                content=r.content,
                kb_id=r.kb_id,
                uid=r.uid,
                file_id=r.file_id,
                metadata=enriched_metadata,
                dense_score=r.dense_score,
                sparse_score=r.sparse_score,
                graph_score=r.graph_score,
                trgm_score=r.trgm_score,
                rrf_score=r.rrf_score,
                final_score=r.final_score,
                source=r.source,
            )
        )

    return annotated


def _apply_temporal_authority_rerank(results: list[SearchResult]) -> list[SearchResult]:
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        temporal_enabled = getattr(s, "kb_temporal_rerank_enabled", False)
        authority_enabled = getattr(s, "kb_authority_rerank_enabled", False)
        if not temporal_enabled and not authority_enabled:
            return results
    except Exception:
        return results

    import datetime as _dt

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
            age_days = (_dt.datetime.now(_dt.UTC) - ts.astimezone(_dt.UTC)).total_seconds() / 86400.0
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
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk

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
    uid: str | None = None,
    top_k: int = 10,
    strategy: str = "hybrid_rerank",
    reranker_enabled: bool = False,
    embedding_model: str | None = None,
    embedding_dim: int | None = None,
    bm25_weight: float | None = None,
    vector_weight: float | None = None,
    rrf_k: int | None = None,
    filters: dict[str, Any] | None = None,
    chat_history: list[dict[str, Any]] | None = None,
) -> list[SearchResult]:
    from agentportcore.engine.infrastructure.knowledge.cache import (
        cache_enabled,
        get_cache,
        make_cache_key,
    )
    from agentportcore.engine.infrastructure.knowledge.retrieval.query_router import apply_router_to_search_params

    settings = get_settings()

    kb_has_parent_child = False
    kb_embedding_models: dict[str, str] = {}
    all_extra_backends: list[dict[str, Any]] = []
    multi_backend_rrf_k = 60
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase as _KB

        async with db_manager.read_session(uid=uid) as _db:
            _result = await _db.execute(
                select(
                    _KB.chunking_strategy,
                    _KB.embedding_model,
                    _KB.embedding_backends,
                    _KB.multi_backend_rrf_k,
                    _KB.id,
                ).where(
                    _KB.id.in_(kb_ids), _KB.uid == uid, ~_KB.is_deleted
                )
            )
            for row in _result.all():
                _strategy, _emb_model, _backends, _rrf_k, _kid = row
                if _strategy == "parent_child":
                    kb_has_parent_child = True
                if _emb_model:
                    kb_embedding_models[_kid] = _emb_model
                    if _backends:
                        try:
                            if isinstance(_backends, list):
                                all_extra_backends.extend(_backends)
                            elif isinstance(_backends, str):
                                import json as _json
                                parsed = _json.loads(_backends)
                                if isinstance(parsed, list):
                                    all_extra_backends.extend(parsed)
                        except Exception:
                            pass
                    if _rrf_k:
                        multi_backend_rrf_k = max(multi_backend_rrf_k, int(_rrf_k))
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
    _crag_tag = ""
    if chat_history:
        import hashlib as _hl
        import json as _j
        _crag_tag = _hl.sha256(
            _j.dumps(chat_history, sort_keys=True, default=str).encode()
        ).hexdigest()[:12]
    cache_key = make_cache_key(
        "kb",
        _kb_tag,
        "search",
        query.lower().strip(),
        resolved_strategy,
        top_k,
        str(filters or {}),
        _crag_tag,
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
    if getattr(settings, "knowledge_rerank_adaptive_enabled", False):
        min_rerank = int(getattr(settings, "knowledge_rerank_adaptive_min", 10))
        max_rerank = int(getattr(settings, "knowledge_rerank_adaptive_max", 60))
        base = settings.knowledge_dense_recall_top_k + settings.knowledge_sparse_recall_top_k
        target = min(max_rerank, max(min_rerank, int(base * 0.25)))
        rerank_top_k = max(rerank_top_k, target)

    resolved_bm25_w = bm25_weight if bm25_weight is not None else settings.knowledge_bm25_weight
    resolved_vector_w = vector_weight if vector_weight is not None else settings.knowledge_vector_weight
    resolved_graph_w = settings.knowledge_graph_weight
    resolved_trgm_w = settings.knowledge_trgm_weight
    resolved_rrf_k = rrf_k if rrf_k is not None else settings.knowledge_rrf_k

    if settings.knowledge_adaptive_weights:
        try:
            from agentportcore.engine.infrastructure.knowledge.retrieval.query_router import route_query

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
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer as _kb_tracer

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

    _expanded_queries: list[str] = [query]
    _hyde_document: str | None = None
    _expansion_applied = False
    _crag_resolved_query: str | None = None
    _crag_strategy: str | None = None
    _crag_entities: list[str] = []

    if settings.knowledge_crag_enabled and chat_history:
        try:
            from agentportcore.engine.infrastructure.knowledge.retrieval.crag import (
                ChatTurn,
                build_augmented_query,
            )

            _turns = [
                ChatTurn(
                    role=str(t.get("role", "user")),
                    content=str(t.get("content", "") or t.get("message", "")),
                    metadata=t.get("metadata", {}) or {},
                )
                for t in chat_history
                if isinstance(t, dict) and (t.get("content") or t.get("message"))
            ]
            if _turns:
                _resolved = await build_augmented_query(
                    query,
                    _turns,
                    max_history_turns=settings.knowledge_crag_max_history_turns,
                    enable_llm_resolution=True,
                    enable_history_summary=settings.knowledge_crag_history_summary_enabled,
                )
                if _resolved.pronouns_resolved and _resolved.resolved != query:
                    query = _resolved.resolved
                    _crag_resolved_query = _resolved.resolved
                    _crag_strategy = _resolved.strategy_used
                    _crag_entities = _resolved.entities_from_history
                    _sla_incr(
                        "knowledge_crag_applied",
                        labels={
                            "strategy": _resolved.strategy_used,
                            "history_turns": str(len(_turns)),
                            "entities_found": str(len(_resolved.entities_from_history)),
                        },
                    )
                elif _resolved.entities_from_history:
                    _crag_entities = _resolved.entities_from_history
                    _crag_strategy = _resolved.strategy_used
        except Exception as exc:
            logger.debug(f"CRAG resolution failed: {exc}; using original query")

    if settings.knowledge_query_expansion_enabled and len(query.strip()) > 12:
        try:
            from agentportcore.engine.infrastructure.knowledge.retrieval.query_expansion import expand_query

            _expansion = await expand_query(
                query,
                enable_rewrites=True,
                enable_subquestions=True,
                enable_hyde=settings.knowledge_hyde_enabled,
                num_rewrites=settings.knowledge_query_expansion_num_rewrites,
                num_subquestions=settings.knowledge_query_expansion_num_subquestions,
            )
            _expanded_queries = _expansion.all_queries()
            _hyde_document = _expansion.hyde_document
            _expansion_applied = len(_expanded_queries) > 1 or _hyde_document is not None
            _sla_incr(
                "knowledge_query_expansion_applied",
                labels={
                    "rewrites": str(len(_expansion.rewrites)),
                    "subquestions": str(len(_expansion.sub_questions)),
                    "hyde": str(bool(_hyde_document)),
                },
            )
        except Exception as exc:
            logger.debug(f"query expansion failed: {exc}; using original query")

    _vector_query = _hyde_document if _hyde_document and use_vector else query
    if not _vector_query:
        _vector_query = query

    dense_hits, sparse_hits, graph_hits, trgm_hits = await _parallel_recall(
         kb_ids=kb_ids,
         query=_vector_query,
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
         extra_backends=all_extra_backends if all_extra_backends else None,
         multi_backend_rrf_k=multi_backend_rrf_k,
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
            from agentportcore.engine.infrastructure.rerankers.factory import get_reranker_backend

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

    if settings.knowledge_sentence_window_enabled and final_results:
        try:
            from agentportcore.engine.infrastructure.knowledge.retrieval.contextual_rag import (
                SentenceWindowConfig,
                build_sentence_windows,
            )

            _sw_config = SentenceWindowConfig(
                sentences_before=settings.knowledge_sentence_window_before,
                sentences_after=settings.knowledge_sentence_window_after,
            )
            _before_sw = len(final_results)
            final_results = build_sentence_windows(final_results, _sw_config)
            _sla_incr(
                "knowledge_sentence_window_applied",
                labels={"input": str(_before_sw), "output": str(len(final_results))},
            )
        except Exception as exc:
            logger.debug(f"sentence-window expansion failed: {exc}")

    if settings.knowledge_auto_merge_enabled and len(final_results) >= 3:
        try:
            from agentportcore.engine.infrastructure.knowledge.retrieval.contextual_rag import (
                AutoMergingConfig,
                auto_merge_results,
            )

            _am_config = AutoMergingConfig(
                group_by=settings.knowledge_auto_merge_group_by,
                max_groups=settings.knowledge_auto_merge_max_groups,
            )
            _before_am = len(final_results)
            final_results, _merged = auto_merge_results(final_results, _am_config)
            if _merged:
                _sla_incr(
                    "knowledge_auto_merge_applied",
                    labels={
                        "input": str(_before_am),
                        "output": str(len(final_results)),
                        "groups_merged": str(len(_merged)),
                    },
                )
        except Exception as exc:
            logger.debug(f"auto-merge failed: {exc}")

    final_results = _normalize_final_scores(final_results)

    if settings.knowledge_context_compaction_enabled and len(final_results) >= 2:
        try:
            from agentportcore.engine.infrastructure.knowledge.retrieval.context_compaction import (
                compact_context,
            )

            _before_cc = len(final_results)
            final_results, _cc_stats = compact_context(
                final_results,
                max_sentences_per_chunk=settings.knowledge_context_compaction_max_sentences,
                max_chars_per_chunk=settings.knowledge_context_compaction_max_chars,
                deduplicate=True,
            )
            _sla_incr(
                "knowledge_context_compaction_applied",
                labels={
                    "before": str(_before_cc),
                    "after": str(len(final_results)),
                    "ratio": str(_cc_stats.get("total_compression_ratio", 1.0)),
                },
            )
        except Exception as exc:
            logger.debug(f"context-compaction failed: {exc}")

    final_results = _annotate_provenance(
        final_results,
        strategy=resolved_strategy,
        original_query=query,
        crag_resolved_query=_crag_resolved_query,
        crag_strategy=_crag_strategy,
        crag_entities=_crag_entities,
        expansion_applied=_expansion_applied,
        hyde_applied=_hyde_document is not None,
        use_vector=use_vector,
        use_bm25=use_bm25,
        use_graph=use_graph,
        use_trgm=use_trgm,
    )

    if _kb_span is not None:
        try:
            _kb_span.set_attribute("result_count", len(final_results))
            _kb_span.set_attribute("latency_ms", (time.perf_counter() - _total_start) * 1000)
            from agentportcore.engine.infrastructure.observability.otel_tracer import tracer as _kb_tracer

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