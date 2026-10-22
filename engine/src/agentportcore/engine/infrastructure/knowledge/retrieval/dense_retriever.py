from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.vector_store import VectorHit


@traced("retrieval.dense_retrieve", attr_keys=("query", "kb_ids", "top_k",))
async def dense_retrieve(
    kb_ids: list[str],
    query: str,
    *,
    uid: str | None = None,
    top_k: int = 100,
    filters: dict[str, Any] | None = None,
    embedding_model: str | None = None,
    embedding_dim: int | None = None,
    kb_embedding_models: dict[str, str] | None = None,
) -> list[VectorHit]:
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.infrastructure.embeddings.service import get_embeddings
    from agentportcore.engine.infrastructure.knowledge.vector.factory import get_vector_store

    s = get_settings()
    model = embedding_model or s.knowledge_default_embedding_model
    dim = embedding_dim or s.knowledge_default_embedding_dim

    try:
        embeddings = await get_embeddings([query], model=model)
        if not embeddings:
            return []
        query_embedding = embeddings[0]
    except Exception as exc:
        logger.warning(f"dense retrieval embedding failed: {exc}")
        return []

    effective_filters = dict(filters) if filters else {}
    if kb_embedding_models:
        effective_filters["_kb_embedding_models"] = kb_embedding_models
    effective_filters["_query_embedding_model"] = model

    store = get_vector_store()
    return await store.search(
        "knowledge_chunks",
        query_embedding,
        top_k=top_k,
        dim=dim,
        kb_ids=kb_ids,
        uid=uid,
        filters=effective_filters,
    )

@traced("retrieval.multi_backend_dense_retrieve", attr_keys=("query", "kb_ids", "backends_count"))
async def multi_backend_dense_retrieve(
    kb_ids: list[str],
    query: str,
    *,
    uid: str | None = None,
    top_k: int = 100,
    filters: dict[str, Any] | None = None,
    primary_model: str | None = None,
    primary_dim: int | None = None,
    kb_embedding_models: dict[str, str] | None = None,
    extra_backends: list[dict[str, Any]] | None = None,
    rrf_k: int = 60,
) -> list[VectorHit]:
    import asyncio

    from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

    if not extra_backends:
        return await dense_retrieve(
            kb_ids,
            query,
            uid=uid,
            top_k=top_k,
            filters=filters,
            embedding_model=primary_model,
            embedding_dim=primary_dim,
            kb_embedding_models=kb_embedding_models,
        )

    tasks: list[Any] = []
    tasks.append(
        safe_create_task(
            dense_retrieve(
                kb_ids,
                query,
                uid=uid,
                top_k=top_k,
                filters=filters,
                embedding_model=primary_model,
                embedding_dim=primary_dim,
                kb_embedding_models=kb_embedding_models,
            )
        )
    )

    for backend in extra_backends:
        b_model = backend.get("model") or backend.get("embedding_model")
        b_dim = backend.get("dim") or backend.get("embedding_dim") or primary_dim
        if not b_model:
            continue
        tasks.append(
            safe_create_task(
                dense_retrieve(
                    kb_ids,
                    query,
                    uid=uid,
                    top_k=top_k,
                    filters=filters,
                    embedding_model=b_model,
                    embedding_dim=b_dim,
                    kb_embedding_models=kb_embedding_models,
                )
            )
        )

    all_results: list[list[VectorHit]] = await asyncio.gather(*tasks)

    return _rrf_fuse_dense(all_results, rrf_k=rrf_k)


def _rrf_fuse_dense(result_groups: list[list[VectorHit]], *, rrf_k: int = 60) -> list[VectorHit]:
    merged: dict[str, VectorHit] = {}
    for group in result_groups:
        for rank, hit in enumerate(group):
            key = getattr(hit, "chunk_id", "") or id(hit)
            rrf_score = 1.0 / (rrf_k + rank + 1)
            if key in merged:
                existing = merged[key]
                setattr(existing, "score", getattr(existing, "score", 0.0) + rrf_score)
            else:
                from copy import deepcopy

                new_hit = deepcopy(hit)
                setattr(new_hit, "score", rrf_score)
                merged[key] = new_hit

    sorted_hits = sorted(merged.values(), key=lambda h: getattr(h, "score", 0.0), reverse=True)
    return sorted_hits


@traced("retrieval.multi_backend_dense_retrieve", attr_keys=("query", "kb_ids", "backends_count"))
async def multi_backend_dense_retrieve(
    kb_ids: list[str],
    query: str,
    *,
    uid: str | None = None,
    top_k: int = 100,
    filters: dict[str, Any] | None = None,
    primary_model: str | None = None,
    primary_dim: int | None = None,
    kb_embedding_models: dict[str, str] | None = None,
    extra_backends: list[dict[str, Any]] | None = None,
    rrf_k: int = 60,
) -> list[VectorHit]:
    import asyncio

    from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

    if not extra_backends:
        return await dense_retrieve(
            kb_ids,
            query,
            uid=uid,
            top_k=top_k,
            filters=filters,
            embedding_model=primary_model,
            embedding_dim=primary_dim,
            kb_embedding_models=kb_embedding_models,
        )

    tasks: list[Any] = []
    tasks.append(
        safe_create_task(
            dense_retrieve(
                kb_ids,
                query,
                uid=uid,
                top_k=top_k,
                filters=filters,
                embedding_model=primary_model,
                embedding_dim=primary_dim,
                kb_embedding_models=kb_embedding_models,
            )
        )
    )

    for backend in extra_backends:
        b_model = backend.get("model") or backend.get("embedding_model")
        b_dim = backend.get("dim") or backend.get("embedding_dim") or primary_dim
        if not b_model:
            continue
        tasks.append(
            safe_create_task(
                dense_retrieve(
                    kb_ids,
                    query,
                    uid=uid,
                    top_k=top_k,
                    filters=filters,
                    embedding_model=b_model,
                    embedding_dim=b_dim,
                    kb_embedding_models=kb_embedding_models,
                )
            )
        )

    all_results: list[list[VectorHit]] = await asyncio.gather(*tasks)

    return _rrf_fuse_dense(all_results, rrf_k=rrf_k)


def _rrf_fuse_dense(result_groups: list[list[VectorHit]], *, rrf_k: int = 60) -> list[VectorHit]:
    merged: dict[str, VectorHit] = {}
    for group in result_groups:
        for rank, hit in enumerate(group):
            key = getattr(hit, "chunk_id", "") or id(hit)
            rrf_score = 1.0 / (rrf_k + rank + 1)
            if key in merged:
                existing = merged[key]
                setattr(existing, "score", getattr(existing, "score", 0.0) + rrf_score)
            else:
                from copy import deepcopy

                new_hit = deepcopy(hit)
                setattr(new_hit, "score", rrf_score)
                merged[key] = new_hit

    sorted_hits = sorted(merged.values(), key=lambda h: getattr(h, "score", 0.0), reverse=True)
    return sorted_hits
