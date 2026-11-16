from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from loguru import logger


@dataclass
class RetrievalResult:
    id: str
    content: str
    score: float
    memory_type: str
    extra: dict[str, Any] | None = None


class HybridRetriever:
    """混合检索器：PG 全文检索(BM25) + pgvector 向量召回 + RRF 融合。

    统一面向 agent_memory_entries / agent_procedural_entries /
    episodic_memory_entries 三张表，按 memory_type 分发。
    """

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def retrieve(
        self,
        query: str,
        *,
        memory_types: list[str] | None = None,
        top_k: int | None = None,
        vector_top_k: int | None = None,
        text_top_k: int | None = None,
        rrf_k: int | None = None,
        similarity_threshold: float | None = None,
    ) -> list[RetrievalResult]:
        """执行混合检索并返回融合结果。"""
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.database import get_database

        settings = get_settings()
        vector_top_k = vector_top_k or settings.memory_retrieval_vector_top_k
        text_top_k = text_top_k or settings.memory_retrieval_text_top_k
        final_top_k = top_k or settings.memory_retrieval_final_top_k
        rrf_k = rrf_k or settings.memory_retrieval_rrf_k
        similarity_threshold = (
            similarity_threshold
            if similarity_threshold is not None
            else settings.memory_retrieval_similarity_threshold
        )

        types = memory_types or ["semantic", "episodic", "procedural"]

        vector_results = await self._vector_retrieve(
            query, types, vector_top_k, similarity_threshold
        )
        text_results = await self._text_retrieve(query, types, text_top_k)

        fused = self._rrf_fuse(vector_results, text_results, rrf_k)
        return fused[:final_top_k]

    async def _vector_retrieve(
        self,
        query: str,
        types: list[str],
        top_k: int,
        threshold: float,
    ) -> list[RetrievalResult]:
        try:
            from agentportcore.engine.application.deps import embeddings
            from agentportcore.engine.infrastructure.postgres.database import get_database

            embs = await embeddings.embed([query])
            if not embs:
                return []
            qvec = [float(v) for v in embs[0]]
        except Exception as exc:
            logger.debug(f"vector retrieve embed failed: {exc}")
            return []

        results: list[RetrievalResult] = []
        try:
            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                for mtype in types:
                    try:
                        rows = await self._vector_query(session, mtype, qvec, top_k, threshold)
                        results.extend(rows)
                    except Exception as exc:
                        logger.debug(f"vector query failed for {mtype}: {exc}")
        except Exception as exc:
            logger.debug(f"vector retrieve failed: {exc}")
        return results

    async def _vector_query(
        self, session: Any, mtype: str, qvec: list[float], top_k: int, threshold: float
    ) -> list[RetrievalResult]:
        from sqlalchemy import text

        if mtype == "semantic":
            sql = text(
                """
                SELECT id, content, 1 - (embedding <=> :qvec) AS score
                FROM agent_memory_entries
                WHERE kind = 'semantic' AND is_archived = FALSE
                  AND embedding IS NOT NULL
                  AND (1 - (embedding <=> :qvec)) >= :threshold
                ORDER BY embedding <=> :qvec
                LIMIT :limit
                """
            )
        elif mtype == "episodic":
            sql = text(
                """
                SELECT id, summary AS content, 1 - (embedding <=> :qvec) AS score
                FROM episodic_memory_entries
                WHERE embedding IS NOT NULL
                  AND (1 - (embedding <=> :qvec)) >= :threshold
                ORDER BY embedding <=> :qvec
                LIMIT :limit
                """
            )
        else:
            sql = text(
                """
                SELECT id, content, 1 - (embedding <=> :qvec) AS score
                FROM agent_procedural_entries
                WHERE is_archived = FALSE
                  AND embedding IS NOT NULL
                  AND (1 - (embedding <=> :qvec)) >= :threshold
                ORDER BY embedding <=> :qvec
                LIMIT :limit
                """
            )

        result = await session.execute(
            sql, {"qvec": qvec, "threshold": threshold, "limit": top_k}
        )
        return [
            RetrievalResult(id=row["id"], content=row["content"], score=float(row["score"]), memory_type=mtype)
            for row in result.mappings().all()
        ]

    async def _text_retrieve(
        self, query: str, types: list[str], top_k: int
    ) -> list[RetrievalResult]:
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from sqlalchemy import text

            db = get_database()
            results: list[RetrievalResult] = []
            async with db.read_session(uid=self._uid) as session:
                for mtype in types:
                    try:
                        if mtype == "semantic":
                            sql = text(
                                """
                                SELECT id, content,
                                       ts_rank_cd(content_tsv, plainto_tsquery('simple', :q)) AS score
                                FROM agent_memory_entries
                                WHERE kind = 'semantic' AND is_archived = FALSE
                                  AND content_tsv @@ plainto_tsquery('simple', :q)
                                ORDER BY score DESC
                                LIMIT :limit
                                """
                            )
                        elif mtype == "episodic":
                            sql = text(
                                """
                                SELECT id, summary AS content,
                                       ts_rank_cd(content_tsv, plainto_tsquery('simple', :q)) AS score
                                FROM episodic_memory_entries
                                WHERE content_tsv @@ plainto_tsquery('simple', :q)
                                ORDER BY score DESC
                                LIMIT :limit
                                """
                            )
                        else:
                            sql = text(
                                """
                                SELECT id, content,
                                       ts_rank_cd(content_tsv, plainto_tsquery('simple', :q)) AS score
                                FROM agent_procedural_entries
                                WHERE is_archived = FALSE
                                  AND content_tsv @@ plainto_tsquery('simple', :q)
                                ORDER BY score DESC
                                LIMIT :limit
                                """
                            )
                        result = await session.execute(sql, {"q": query, "limit": top_k})
                        results.extend(
                            RetrievalResult(id=row["id"], content=row["content"], score=float(row["score"]), memory_type=mtype)
                            for row in result.mappings().all()
                        )
                    except Exception as exc:
                        logger.debug(f"text query failed for {mtype}: {exc}")
            return results
        except Exception as exc:
            logger.debug(f"text retrieve failed: {exc}")
            return []

    @staticmethod
    def _rrf_fuse(
        vector_results: list[RetrievalResult],
        text_results: list[RetrievalResult],
        k: int,
    ) -> list[RetrievalResult]:
        scores: dict[tuple[str, str], float] = {}
        entries: dict[tuple[str, str], RetrievalResult] = {}

        for rank, r in enumerate(vector_results):
            key = (r.memory_type, r.id)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
            entries[key] = r
        for rank, r in enumerate(text_results):
            key = (r.memory_type, r.id)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
            entries[key] = r

        fused = []
        for key, score in scores.items():
            entry = entries[key]
            fused.append(
                RetrievalResult(
                    id=entry.id,
                    content=entry.content,
                    score=score,
                    memory_type=entry.memory_type,
                    extra=entry.extra,
                )
            )
        fused.sort(key=lambda x: x.score, reverse=True)
        return fused