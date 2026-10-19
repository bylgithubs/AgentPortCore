from __future__ import annotations

from typing import Any

from loguru import logger

from agentmesh.engine.domain.ports.vector_store import VectorHit, VectorStorePort


class PgVectorStore(VectorStorePort):
    async def create_table(self, table_name: str, dim: int) -> None:
        return None

    async def ensure_index(self, table_name: str, index_type: str = "hnsw") -> None:
        from agentmesh.engine.infrastructure.postgres.database import db_manager

        async with db_manager.session() as db:
            from sqlalchemy import text

            count_row = await db.execute(
                text("SELECT reltuples FROM pg_class WHERE relname = 'knowledge_chunks'")
            )
            est_count = float(count_row.scalar() or 0)

            if est_count < 1000:
                logger.info(
                    f"pgvector index skipped: estimated {est_count:.0f} rows < 1000 threshold"
                )
                return

            if index_type == "hnsw":
                await db.execute(
                    text(
                        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_knowledge_chunks_embedding_hnsw "
                        "ON knowledge_chunks USING hnsw (embedding vector_cosine_ops) "
                        "WITH (m = 16, ef_construction = 64)"
                    )
                )
            elif index_type == "ivfflat":
                lists = max(int(est_count**0.5), 100)
                await db.execute(
                    text(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_knowledge_chunks_embedding_ivfflat "
                        f"ON knowledge_chunks USING ivfflat (embedding vector_cosine_ops) "
                        f"WITH (lists = {lists})"
                    )
                )
            elif index_type == "hnsw_halfvec":
                await db.execute(
                    text(
                        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_knowledge_chunks_embedding_hnsw_halfvec "
                        "ON knowledge_chunks USING hnsw ((embedding::halfvec(1536)) halfvec_cosine_ops) "
                        "WITH (m = 16, ef_construction = 64)"
                    )
                )
            logger.info(f"pgvector {index_type} index ensured on {table_name} ({est_count:.0f} rows)")

    async def upsert(
        self,
        table_name: str,
        rows: list[dict[str, Any]],
        *,
        dim: int,
    ) -> None:
        from agentmesh.engine.infrastructure.postgres.database import db_manager
        from sqlalchemy import text

        if not rows:
            return

        values_clause = ", ".join(
            f"(:id_{i}, :kb_id_{i}, :uid_{i}, :embedding_{i})"
            for i in range(len(rows))
        )
        params: dict[str, Any] = {}
        for i, row in enumerate(rows):
            params[f"id_{i}"] = row["id"]
            params[f"kb_id_{i}"] = row.get("kb_id")
            params[f"uid_{i}"] = row.get("uid")
            emb = row.get("embedding")
            params[f"embedding_{i}"] = str(emb) if emb is not None else None

        upsert_sql = (
            f"INSERT INTO {table_name} (id, kb_id, uid, embedding) "
            f"VALUES {values_clause} "
            f"ON CONFLICT (id) DO UPDATE SET "
            f"embedding = EXCLUDED.embedding"
        )

        async with db_manager.session() as db:
            try:
                await db.execute(text(upsert_sql), params)
            except Exception:
                logger.warning("pgvector upsert ON CONFLICT failed, falling back to update-only")
                for row in rows:
                    if row.get("embedding") is not None:
                        try:
                            await db.execute(
                                text(
                                    f"UPDATE {table_name} SET embedding = :emb WHERE id = :id"
                                ),
                                {"emb": str(row["embedding"]), "id": row["id"]},
                            )
                        except Exception:
                            pass

    async def search(
        self,
        table_name: str,
        query_embedding: list[float],
        *,
        top_k: int = 10,
        dim: int,
        kb_ids: list[str] | None = None,
        uid: str | None = None,
        filters: dict[str, Any] | None = None,
    ) -> list[VectorHit]:
        from agentmesh.engine.domain.ports.vector_store import validate_filters
        from agentmesh.engine.infrastructure.postgres.database import db_manager

        validated = validate_filters(filters)
        filters_eq = {vf.field: vf.value for vf in validated if vf.op == "eq"}

        async with db_manager.read_session(uid=uid) as db:
            import json as _json
            from sqlalchemy import text as _text

            sql_parts = [
                "SELECT id, content, extra_metadata, kb_id, uid, file_id, is_deleted,",
                "embedding <=> CAST(:q_embedding AS vector) AS distance",
                f"FROM {table_name}",
                "WHERE is_deleted = FALSE AND embedding IS NOT NULL",
            ]
            if kb_ids:
                ph = ", ".join(f":kb_{i}" for i in range(len(kb_ids)))
                sql_parts.append(f"AND kb_id IN ({ph})")
            if uid:
                sql_parts.append("AND uid = :uid")
            if filters_eq:
                sql_parts.append("AND extra_metadata @> CAST(:filters::jsonb AS jsonb)")
            sql_parts.append("ORDER BY distance")
            sql_parts.append("LIMIT :top_k")

            sql = " ".join(sql_parts)
            params: dict[str, object] = {
                "q_embedding": str(query_embedding),
                "top_k": top_k,
            }
            if kb_ids:
                for i, kb in enumerate(kb_ids):
                    params[f"kb_{i}"] = kb
            if uid:
                params["uid"] = uid
            if filters_eq:
                params["filters"] = _json.dumps(filters_eq)

            result = await db.execute(_text(sql), params)
            rows = result.all()

            hits: list[VectorHit] = []
            for row in rows:
                dist_value = float(row.distance) if row.distance is not None else 1.0
                score = 1.0 - dist_value
                if score < 0:
                    score = 0.0
                hits.append(
                    VectorHit(
                        chunk_id=row.id,
                        content=row.content,
                        metadata=row.extra_metadata or {},
                        score=score,
                        kb_id=row.kb_id,
                        uid=row.uid,
                        file_id=row.file_id,
                    )
                )
            return hits

    async def delete_by_ids(self, table_name: str, ids: list[str]) -> None:
        from agentmesh.engine.infrastructure.postgres.database import db_manager
        from agentmesh.engine.infrastructure.postgres.models import KnowledgeChunk

        async with db_manager.session() as db:
            from sqlalchemy import update

            await db.execute(
                update(KnowledgeChunk)
                .where(KnowledgeChunk.id.in_(ids))
                .values(is_deleted=True)
            )

    async def soft_delete_by_kb(self, table_name: str, kb_id: str) -> None:
        from agentmesh.engine.infrastructure.postgres.database import db_manager
        from agentmesh.engine.infrastructure.postgres.models import KnowledgeChunk

        async with db_manager.session() as db:
            from sqlalchemy import update

            await db.execute(
                update(KnowledgeChunk)
                .where(KnowledgeChunk.kb_id == kb_id)
                .values(is_deleted=True)
            )


def get_vector_store() -> VectorStorePort:
    from agentmesh.engine.infrastructure.knowledge.vector.factory import get_vector_store as _get_factory_store
    return _get_factory_store()