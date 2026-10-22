from __future__ import annotations

from typing import Any

from agentportcore.engine.infrastructure.knowledge.retrieval.sparse_retriever import SparseHit
from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


async def _pg_trgm_available() -> bool:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    try:
        from sqlalchemy import text

        async with db_manager.read_session() as db:
            result = await db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm' LIMIT 1"))
            return result.scalar() is not None
    except Exception:
        return False


@traced("retrieval.trgm_retrieve", attr_keys=("query", "kb_ids", "top_k",))
async def trgm_retrieve(
    kb_ids: list[str],
    query: str,
    *,
    uid: str | None = None,
    top_k: int = 50,
    filters: dict[str, Any] | None = None,
    similarity_threshold: float = 0.15,
) -> list[SparseHit]:
    import json as _json

    from agentportcore.engine.infrastructure.postgres.database import db_manager

    if not query or len(query.strip()) < 2:
        return []

    pg_trgm_on = await _pg_trgm_available()
    if not pg_trgm_on:
        return []

    try:
        import json as _json

        from sqlalchemy import text as _text

        sql_parts = [
            "SELECT id, content, kb_id, uid, file_id, extra_metadata,",
            "similarity(content, :query) AS trgm_score",
            "FROM knowledge_chunks",
            "WHERE is_deleted = FALSE",
            "AND similarity(content, :query) >= :threshold",
        ]
        if kb_ids:
            ph = ", ".join(f":kb_{i}" for i in range(len(kb_ids)))
            sql_parts.append(f"AND kb_id IN ({ph})")
        if uid:
            sql_parts.append("AND uid = :uid")
        if filters:
            sql_parts.append("AND extra_metadata @> CAST(:filters::jsonb AS jsonb)")
        sql_parts.append("ORDER BY trgm_score DESC")
        sql_parts.append("LIMIT :top_k")

        sql = " ".join(sql_parts)
        params: dict[str, Any] = {
            "query": query,
            "threshold": similarity_threshold,
            "top_k": top_k,
        }
        if kb_ids:
            for i, kb in enumerate(kb_ids):
                params[f"kb_{i}"] = kb
        if uid:
            params["uid"] = uid
        if filters:
            params["filters"] = _json.dumps(filters)

        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(_text(sql), params)
            rows = result.all()

        hits: list[SparseHit] = []
        for row in rows:
            hits.append(
                SparseHit(
                    chunk_id=row.id,
                    content=row.content,
                    score=float(row.trgm_score or 0.0),
                    kb_id=row.kb_id,
                    uid=row.uid,
                    file_id=row.file_id,
                    metadata=row.extra_metadata or {},
                )
            )
        return hits
    except Exception as exc:
        logger.warning(f"trigram retrieval failed: {exc}")
        return []
