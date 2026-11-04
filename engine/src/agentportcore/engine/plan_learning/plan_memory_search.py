from __future__ import annotations

import logging
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class PlanMemorySearch:
    """PlanMemory PG原生混合检索服务.

    RRF (Reciprocal Rank Fusion) 融合 Dense (pgvector HNSW) + Sparse (tsvector BM25-like)
    PG native Binary Quantization 向量
    """

    def __init__(
        self,
        pg_pool: Any,
        redis_client: Any | None = None,
        hybrid_config: dict[str, Any] | None = None,
    ) -> None:
        self.pg_pool = pg_pool
        self.redis = redis_client
        self.rrf_k = hybrid_config.get("rrf_k", 60) if hybrid_config else 60
        self.dense_weight = hybrid_config.get("dense_weight", 0.5) if hybrid_config else 0.5
        self.sparse_weight = hybrid_config.get("sparse_weight", 0.5) if hybrid_config else 0.5
        self.top_n = hybrid_config.get("top_n", 10) if hybrid_config else 10

    async def hybrid_search(
        self,
        query: str,
        query_embedding: list[float] | None = None,
        complexity: str | None = None,
        tenant_id: str = "global",
    ) -> list[dict[str, Any]]:
        """PG原生 RRF 融合 Dense + Sparse 检索."""
        results: list[dict[str, Any]] = []

        if query_embedding is not None:
            try:
                dense = await self._dense_search(
                    query_embedding, complexity, tenant_id
                )
                sparse = await self._sparse_search(query, complexity, tenant_id)
                results = self._rrf_fuse(dense, sparse)
            except Exception as exc:
                logger.warning(f"[PlanMemorySearch] hybrid failed, fallback to dense: {exc}")
                results = await self._dense_search_fallback(query_embedding, complexity, tenant_id)
        else:
            try:
                results = await self._sparse_search(query, complexity, tenant_id)
            except Exception as exc:
                logger.warning(f"[PlanMemorySearch] sparse failed: {exc}")

        return results[: self.top_n]

    async def _dense_search(
        self,
        embedding: list[float],
        complexity: str | None,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self.pg_pool is None:
            return []
        try:
            filters = ["tenant_id = $1"]
            params: list[Any] = [tenant_id]
            param_offset = 2

            if complexity:
                filters.append(f"complexity = ${param_offset}")
                params.append(complexity)
                param_offset += 1

            sql = f"""
                SELECT id, user_input, complexity, success_rate, feedback_count,
                       created_at,
                       embedding <=> ${param_offset}::vector AS distance
                FROM plan_memory_v20
                WHERE {' AND '.join(filters)}
                ORDER BY distance ASC
                LIMIT 50
            """
            params.append(embedding)

            async with self.pg_pool.acquire() as conn:
                from pgvector.asyncpg import register_vector
                try:
                    await register_vector(conn)
                except Exception:
                    pass
                rows = await conn.fetch(sql, *params)

            return [
                {
                    "id": r["id"],
                    "user_input": r["user_input"],
                    "complexity": r["complexity"],
                    "success_rate": float(r["success_rate"] or 0),
                    "feedback_count": r["feedback_count"],
                    "created_at": str(r["created_at"]),
                    "distance": float(r["distance"] or 1.0),
                    "dense_rank": i + 1,
                    "score": 1.0 / (i + 1 + self.rrf_k),
                }
                for i, r in enumerate(rows)
            ]
        except Exception as exc:
            logger.warning(f"[PlanMemorySearch] dense search error: {exc}")
            return []

    async def _sparse_search(
        self,
        query: str,
        complexity: str | None,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self.pg_pool is None:
            return []
        try:
            filters = ["tenant_id = $1"]
            params: list[Any] = [tenant_id]
            param_offset = 2

            if complexity:
                filters.append(f"complexity = ${param_offset}")
                params.append(complexity)
                param_offset += 1

            filters.append(f"plan_tsv @@ plainto_tsquery('simple', ${param_offset})")
            params.append(query)
            param_offset += 1

            sql = f"""
                SELECT id, user_input, complexity, success_rate, feedback_count,
                       created_at,
                       ts_rank(plan_tsv, plainto_tsquery('simple', ${param_offset - 1})) AS rank_score
                FROM plan_memory_v20
                WHERE {' AND '.join(filters)}
                ORDER BY rank_score DESC
                LIMIT 50
            """
            async with self.pg_pool.acquire() as conn:
                rows = await conn.fetch(sql, *params)

            return [
                {
                    "id": r["id"],
                    "user_input": r["user_input"],
                    "complexity": r["complexity"],
                    "success_rate": float(r["success_rate"] or 0),
                    "feedback_count": r["feedback_count"],
                    "created_at": str(r["created_at"]),
                    "rank_score": float(r["rank_score"] or 0),
                    "sparse_rank": i + 1,
                    "score": 1.0 / (i + 1 + self.rrf_k),
                }
                for i, r in enumerate(rows)
            ]
        except Exception as exc:
            logger.debug(f"[PlanMemorySearch] sparse search (tsvector) error, trying ILIKE: {exc}")
            try:
                sql = f"""
                    SELECT id, user_input, complexity, success_rate, feedback_count, created_at
                    FROM plan_memory_v20
                    WHERE tenant_id = $1
                      AND user_input ILIKE $2
                    LIMIT 20
                """
                async with self.pg_pool.acquire() as conn:
                    rows = await conn.fetch(sql, tenant_id, f"%{query[:20]}%")
                return [
                    {
                        "id": r["id"],
                        "user_input": r["user_input"],
                        "complexity": r["complexity"],
                        "success_rate": float(r["success_rate"] or 0),
                        "feedback_count": r["feedback_count"],
                        "created_at": str(r["created_at"]),
                        "sparse_rank": i + 1,
                        "score": 1.0 / (i + 1 + self.rrf_k),
                    }
                    for i, r in enumerate(rows)
                ]
            except Exception as exc2:
                logger.warning(f"[PlanMemorySearch] ILIKE fallback also failed: {exc2}")
                return []

    async def _dense_search_fallback(
        self,
        embedding: list[float],
        complexity: str | None,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        return await self._dense_search(embedding, complexity, tenant_id)

    def _rrf_fuse(
        self,
        dense_results: list[dict[str, Any]],
        sparse_results: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        scores: dict[int, dict[str, Any]] = {}

        for r in dense_results:
            rid = r["id"]
            scores[rid] = scores.get(rid, {})
            scores[rid]["id"] = rid
            scores[rid]["user_input"] = r.get("user_input", "")
            scores[rid]["complexity"] = r.get("complexity", "")
            scores[rid]["success_rate"] = r.get("success_rate", 0)
            scores[rid]["feedback_count"] = r.get("feedback_count", 0)
            scores[rid]["dense_score"] = r.get("score", 0)
            scores[rid]["rrf_score"] = self.dense_weight * r.get("score", 0)

        for r in sparse_results:
            rid = r["id"]
            if rid not in scores:
                scores[rid] = {
                    "id": rid,
                    "user_input": r.get("user_input", ""),
                    "complexity": r.get("complexity", ""),
                    "success_rate": r.get("success_rate", 0),
                    "feedback_count": r.get("feedback_count", 0),
                    "dense_score": 0,
                    "rrf_score": 0,
                }
            scores[rid]["sparse_score"] = r.get("score", 0)
            scores[rid]["rrf_score"] = scores[rid].get("rrf_score", 0) + self.sparse_weight * r.get("score", 0)

        return sorted(scores.values(), key=lambda x: x.get("rrf_score", 0), reverse=True)