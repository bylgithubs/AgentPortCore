from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


@dataclass
class SparseHit:
    chunk_id: str
    content: str
    score: float
    kb_id: str | None = None
    uid: str | None = None
    file_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExtensionCapabilities:
    pg_search: bool = False
    pg_bm25: bool = False
    pg_jieba: bool = False
    zhparser: bool = False
    tsvector_gin: bool = False
    bm25_index_on_chunks: bool = False


_caps: ExtensionCapabilities | None = None
_caps_checked = False


async def _detect_capabilities() -> ExtensionCapabilities:
    global _caps, _caps_checked
    if _caps_checked and _caps is not None:
        return _caps

    from agentportcore.engine.infrastructure.postgres.database import db_manager

    caps = ExtensionCapabilities()
    try:
        from sqlalchemy import text

        async with db_manager.read_session() as db:
            row = await db.execute(
                text(
                    "SELECT extname FROM pg_extension WHERE extname IN ('pg_search', 'pg_bm25', 'pg_jieba', 'zhparser')"
                )
            )
            names = {r[0] for r in row.all()}
            caps.pg_search = "pg_search" in names
            caps.pg_bm25 = "pg_bm25" in names
            caps.pg_jieba = "pg_jieba" in names
            caps.zhparser = "zhparser" in names

            try:
                idx_row = await db.execute(
                    text(
                        "SELECT 1 FROM pg_indexes WHERE indexdef LIKE '%tsvector%' "
                        "AND tablename = 'knowledge_chunks' LIMIT 1"
                    )
                )
                caps.tsvector_gin = idx_row.scalar() is not None
            except Exception:
                caps.tsvector_gin = False

            try:
                idx_row = await db.execute(
                    text(
                        "SELECT 1 FROM pg_indexes WHERE indexdef LIKE '%bm25%' "
                        "AND tablename = 'knowledge_chunks' LIMIT 1"
                    )
                )
                caps.bm25_index_on_chunks = idx_row.scalar() is not None
            except Exception:
                caps.bm25_index_on_chunks = False
    except Exception as exc:
        logger.warning(f"sparse retriever extension detection failed: {exc}")

    _caps = caps
    _caps_checked = True
    return caps


@traced("retrieval.sparse_retrieve", attr_keys=("query", "kb_ids", "top_k",))
async def sparse_retrieve(
    kb_ids: list[str],
    query: str,
    *,
    uid: str | None = None,
    top_k: int = 50,
    filters: dict[str, Any] | None = None,
    language: str = "english",
) -> list[SparseHit]:
    import json as _json

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk

    caps = await _detect_capabilities()
    try:
        from sqlalchemy import text

        async with db_manager.read_session(uid=uid) as db:
            if caps.pg_search and caps.bm25_index_on_chunks:
                return await _query_pg_search_bm25(db, kb_ids, uid, query, top_k, filters, KnowledgeChunk, text, _json)
            if caps.pg_bm25:
                return await _query_pg_bm25(db, kb_ids, uid, query, top_k, filters, KnowledgeChunk, text, _json)
            return await _query_ts_rank(db, kb_ids, uid, query, top_k, filters, KnowledgeChunk, text, _json, language)
    except Exception as exc:
        logger.warning(f"sparse retrieval (BM25) failed: {exc}")
        return []


async def _query_pg_search_bm25(
    db: Any,
    kb_ids: list[str],
    uid: str | None,
    query: str,
    top_k: int,
    filters: dict[str, Any] | None,
    Chunk: Any,
    text: Any,
    _json: Any,
) -> list[SparseHit]:
    tbl = Chunk.__tablename__
    score_expr = text("paradedb.score(c.content)")

    sql_parts = [
        f"SELECT c.*, {score_expr.text} AS bm25_score",
        f"FROM {tbl} c",
        "WHERE c.content @@@ :query",
    ]
    if filters:
        sql_parts.append("AND c.extra_metadata @> CAST(:filters_jsonb AS jsonb)")
    sql_parts.extend(
        [
            "AND c.is_deleted = FALSE",
        ]
    )
    if kb_ids:
        placeholders = ", ".join(f":kb_{i}" for i in range(len(kb_ids)))
        sql_parts.append(f"AND c.kb_id IN ({placeholders})")
    if uid:
        sql_parts.append("AND c.uid = :uid")

    sql_parts.append(f"ORDER BY {score_expr.text} DESC")
    sql_parts.append("LIMIT :top_k")

    sql = " ".join(sql_parts)

    params: dict[str, Any] = {"query": query, "top_k": top_k}
    if filters:
        params["filters_jsonb"] = _json.dumps(filters)
    if uid:
        params["uid"] = uid
    for i, kb in enumerate(kb_ids):
        params[f"kb_{i}"] = kb

    result = await db.execute(text(sql), params)
    rows = result.all()
    hits: list[SparseHit] = []
    for row in rows:
        bm25_score = float(row.bm25_score or 0.0)
        chunk_id = str(row.id)
        content = str(row.content or "")
        extra_meta = row.extra_metadata
        hits.append(
            SparseHit(
                chunk_id=chunk_id,
                content=content,
                metadata=extra_meta or {},
                score=bm25_score,
                kb_id=str(row.kb_id) if row.kb_id else None,
                uid=str(row.uid) if row.uid else None,
                file_id=str(row.file_id) if row.file_id else None,
            )
        )
    return hits


async def _query_pg_bm25(
    db: Any,
    kb_ids: list[str],
    uid: str | None,
    query: str,
    top_k: int,
    filters: dict[str, Any] | None,
    Chunk: Any,
    text: Any,
    _json: Any,
) -> list[SparseHit]:
    rank_col = text("bm25(:query, COALESCE(content, ''))")

    from sqlalchemy import select

    stmt = select(Chunk, rank_col.label("bm25_score")).where(~Chunk.is_deleted)
    if kb_ids:
        stmt = stmt.where(Chunk.kb_id.in_(kb_ids))
    if uid:
        stmt = stmt.where(Chunk.uid == uid)
    if filters:
        stmt = stmt.where(Chunk.extra_metadata.op("@>")(text(":filters::jsonb")))

    stmt = stmt.order_by(rank_col.desc()).limit(top_k)

    params: dict[str, Any] = {"query": query}
    if filters:
        params["filters"] = _json.dumps(filters)

    result = await db.execute(stmt, params)
    rows = result.all()
    hits: list[SparseHit] = []
    for row in rows:
        chunk = row[0]
        bm25_score = float(row.bm25_score or 0.0)
        hits.append(
            SparseHit(
                chunk_id=chunk.id,
                content=chunk.content,
                metadata=chunk.extra_metadata or {},
                score=bm25_score,
                kb_id=chunk.kb_id,
                uid=chunk.uid,
                file_id=chunk.file_id,
            )
        )
    return hits


async def _query_ts_rank(
    db: Any,
    kb_ids: list[str],
    uid: str | None,
    query: str,
    top_k: int,
    filters: dict[str, Any] | None,
    Chunk: Any,
    text: Any,
    _json: Any,
    language: str,
) -> list[SparseHit]:
    lang_config = await _resolve_ts_config(language)
    rank_col = text(
        f"ts_rank_cd(to_tsvector('{lang_config}', {Chunk.content.name}), plainto_tsquery('{lang_config}', :query))"
    )
    ts_match = text(f"to_tsvector('{lang_config}', {Chunk.content.name}) @@ plainto_tsquery('{lang_config}', :query)")

    from sqlalchemy import select

    stmt = select(Chunk, rank_col.label("bm25_score")).where(~Chunk.is_deleted)
    if kb_ids:
        stmt = stmt.where(Chunk.kb_id.in_(kb_ids))
    if uid:
        stmt = stmt.where(Chunk.uid == uid)
    if filters:
        stmt = stmt.where(Chunk.extra_metadata.op("@>")(text(":filters::jsonb")))

    stmt = stmt.where(ts_match).order_by(rank_col.desc()).limit(top_k)

    params: dict[str, Any] = {"query": query}
    if filters:
        params["filters"] = _json.dumps(filters)

    result = await db.execute(stmt, params)
    rows = result.all()
    hits: list[SparseHit] = []
    for row in rows:
        chunk = row[0]
        bm25_score = float(row.bm25_score or 0.0)
        hits.append(
            SparseHit(
                chunk_id=chunk.id,
                content=chunk.content,
                metadata=chunk.extra_metadata or {},
                score=bm25_score,
                kb_id=chunk.kb_id,
                uid=chunk.uid,
                file_id=chunk.file_id,
            )
        )
    return hits


async def _resolve_ts_config(language: str) -> str:
    caps = await _detect_capabilities()
    lang_lower = language.lower()

    if lang_lower in ("chinese", "zh", "ja", "japanese", "korean", "ko"):
        if caps.pg_jieba:
            return "jieba"
        if caps.zhparser:
            return "zhparser"
        return "simple"

    mapping = {
        "english": "english",
        "en": "english",
    }
    return mapping.get(lang_lower, "simple")


def _to_ts_config(language: str) -> str:
    mapping = {
        "english": "english",
        "en": "english",
        "chinese": "simple",
        "zh": "simple",
        "ja": "simple",
        "japanese": "simple",
        "korean": "simple",
        "default": "simple",
    }
    return mapping.get(language.lower(), "simple")
