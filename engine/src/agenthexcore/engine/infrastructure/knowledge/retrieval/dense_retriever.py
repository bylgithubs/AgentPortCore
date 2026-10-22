from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

from agenthexcore.engine.infrastructure.observability.otel_tracer import traced

if TYPE_CHECKING:
    from agenthexcore.engine.domain.ports.vector_store import VectorHit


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
    from agenthexcore.engine.config.settings import get_settings
    from agenthexcore.engine.infrastructure.embeddings.service import get_embeddings
    from agenthexcore.engine.infrastructure.knowledge.vector.factory import get_vector_store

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