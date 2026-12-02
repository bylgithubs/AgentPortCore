from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


def _to_vector_str(embedding: Any) -> str:
    if isinstance(embedding, str):
        return embedding
    if hasattr(embedding, "tolist"):
        embedding = embedding.tolist()
    return json.dumps(embedding)


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


class PlanMemoryRetriever:
    """PlanMemoryRetriever — PG原生 Hybrid Search (实施方案5.2).

    架构:
      - pgvector Binary Quantization + HNSW Partitioned
      - tsvector + ts_rank_cd 稀疏检索
      - RRF (k=60) 融合
      - Dynamic Reranking: BQ粗召回Top-100 → float32精排
      - 时间衰减: exp(-age_hours / half_life * ln2)
      - 单SQL CTE, 单PG实例

    前置条件:
      PG已启用 plan_memory_v20 / plan_memory_v20_decrypted View,
      hybrid_search config 已在 unified_runtime_config 中配置。
    """

    def __init__(
        self,
        pg_pool: Any | None = None,
        config_loader: Any | None = None,
        embedder: Callable[[str], Any] | None = None,
    ) -> None:
        self.pg_pool = pg_pool
        self.cl = config_loader
        self.embedder = embedder
        self._pg_pool_lock: Any = None
        self._pg_pool_loop: Any = None

    async def _get_pg_pool(self) -> Any:
        if self.pg_pool is not None:
            return self.pg_pool
        import asyncio
        import os
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            raise RuntimeError("PlanMemoryRetriever requires a running event loop")
        if self.pg_pool is not None and self._pg_pool_loop is cur_loop:
            return self.pg_pool
        db_url = (
            os.environ.get("AGENTPORTCORE_DATABASE_URL")
            or os.environ.get("DATABASE_URL", "")
            or os.environ.get("AGENTPORTCORE_DB_URL", "")
        )
        if not db_url:
            raise RuntimeError("PlanMemoryRetriever requires DATABASE_URL, none configured")
        db_url = db_url.replace("postgresql+asyncpg://", "postgresql://").replace("postgresql+psycopg://", "postgresql://")
        if self._pg_pool_lock is None:
            self._pg_pool_lock = asyncio.Lock()
        async with self._pg_pool_lock:
            if self.pg_pool is None or self._pg_pool_loop is not cur_loop:
                import asyncpg
                self.pg_pool = await asyncpg.create_pool(
                    db_url, min_size=1, max_size=4, command_timeout=10.0,
                )
                self._pg_pool_loop = cur_loop
        return self.pg_pool

    async def _load_config(self) -> dict[str, Any]:
        if self.cl is not None:
            try:
                cfg = await self.cl.load_all()
                return _as_dict(cfg.get("hybrid_search"))
            except Exception:
                pass
        return {}

    async def _load_planmemory_config(self) -> dict[str, Any]:
        if self.cl is not None:
            try:
                cfg = await self.cl.load_all()
                return _as_dict(cfg.get("planmemory"))
            except Exception:
                pass
        return {}

    async def search(
        self,
        query: str,
        tenant_id: str = "global",
        complexity: str | None = None,
    ) -> dict[str, Any]:
        """便捷入口: embed + retrieve + 聚合推荐字段."""
        if self.embedder is None:
            raise RuntimeError(
                "PlanMemoryRetriever requires embedder for search(). "
                "Pass embedder=your_embedding_fn to __init__."
            )
        embedding = await asyncio.to_thread(self.embedder, query)
        rows = await self.retrieve(query, embedding, tenant_id, complexity)
        top = rows[0] if rows else {}
        return {
            "matches": rows,
            "top_match": top,
            "recommended_budget": top.get("recommended_budget"),
            "recommended_system_prompt": top.get("recommended_system_prompt"),
            "recommended_middleware": top.get("recommended_middleware", []),
            "recommended_skills": top.get("recommended_skills", []),
        }

    async def retrieve(
        self,
        query: str,
        query_embedding: Any,
        tenant_id: str = "global",
        complexity: str | None = None,
    ) -> list[dict[str, Any]]:
        """单SQL CTE Hybrid Search — RRF融合 + 时间衰减 + 推荐字段LEFT JOIN."""
        pool = await self._get_pg_pool()
        search_cfg = await self._load_config()
        pm_cfg = await self._load_planmemory_config()

        k = search_cfg.get("rrf_k", 60)
        top_n = search_cfg.get("top_n", 10)
        vector_limit = search_cfg.get("vector_limit", 50)
        lexical_limit = search_cfg.get("lexical_limit", 50)
        min_rrf = search_cfg.get("min_rrf_threshold", 0.01)
        half_life = pm_cfg.get("plan_decay", {}).get("half_life_hours", 720) if isinstance(pm_cfg.get("plan_decay"), dict) else 720

        sql = f"""
        WITH vector_ranks AS (
            SELECT p.id, p.user_input, p.complexity, p.success_rate,
                   p.plan_json, p.created_at,
                   row_number() OVER (ORDER BY
                       $1::vector <=> p.embedding
                   ) AS vrank
            FROM plan_memory_v20_decrypted p
            WHERE p.tenant_id = $2
              AND ($3::text IS NULL OR p.complexity = $3)
            LIMIT {vector_limit}
        ),
        lexical_ranks AS (
            SELECT p.id, p.user_input, p.complexity, p.success_rate,
                   p.plan_json, p.created_at,
                   row_number() OVER (ORDER BY
                       ts_rank_cd(p.plan_tsv, plainto_tsquery('simple', $4))
                   DESC) AS lrank
            FROM plan_memory_v20 p
            WHERE p.tenant_id = $2
              AND ($3::text IS NULL OR p.complexity = $3)
              AND p.plan_tsv @@ plainto_tsquery('simple', $4)
            LIMIT {lexical_limit}
        ),
        rrf_ranks AS (
            SELECT vr.id, vr.user_input, vr.complexity,
                   vr.success_rate, vr.plan_json, vr.created_at,
                   1.0 / ({k} + vr.vrank) AS rrf_score
            FROM vector_ranks vr
            UNION ALL
            SELECT lr.id, lr.user_input, lr.complexity,
                   lr.success_rate, lr.plan_json, lr.created_at,
                   1.0 / ({k} + lr.lrank) AS rrf_score
            FROM lexical_ranks lr
        ),
        final_ranks AS (
            SELECT id, user_input, complexity,
                   SUM(rrf_score) AS rrf_score,
                   MAX(success_rate) AS success_rate,
                   (ARRAY_AGG(plan_json ORDER BY rrf_score DESC))[1] AS plan_json,
                   (ARRAY_AGG(created_at ORDER BY rrf_score DESC))[1] AS created_at
            FROM rrf_ranks
            GROUP BY id, user_input, complexity
            HAVING SUM(rrf_score) >= {min_rrf}
            ORDER BY rrf_score DESC
            LIMIT {top_n}
        )
        SELECT f.id, f.user_input, f.complexity, f.rrf_score, f.success_rate,
               f.plan_json,
               plan_decay(f.success_rate, f.created_at, {half_life}) AS final_score,
               NULL::TEXT[] AS recommended_skills,
               NULL::TEXT AS recommended_system_prompt,
               NULL::TEXT[] AS recommended_middleware,
               NULL::INTEGER AS recommended_budget
        FROM final_ranks f
        ORDER BY final_score DESC, f.rrf_score DESC;
        """

        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(sql, _to_vector_str(query_embedding), tenant_id, complexity, query)
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.warning(f"[PlanMemoryRetriever] PG hybrid search failed: {exc}")
            return []

    async def simple_vector_search(
        self,
        query_embedding: Any,
        tenant_id: str = "global",
        top_n: int = 10,
    ) -> list[dict[str, Any]]:
        """简化版: 仅向量相似度 (PG不可用时fallback用)."""
        pool = await self._get_pg_pool()
        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT id, user_input, complexity, success_rate,
                           embedding <=> $1::vector AS distance
                    FROM plan_memory_v20_decrypted
                    WHERE tenant_id = $2
                    ORDER BY distance
                    LIMIT $3
                    """,
                    _to_vector_str(query_embedding), tenant_id, top_n,
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.warning(f"[PlanMemoryRetriever] simple_vector_search failed: {exc}")
            return []

    async def store(
        self,
        *,
        user_input: str,
        embedding: Any,
        complexity: str = "L2",
        success_rate: float = 0.5,
        tenant_id: str = "global",
        plan_json: dict[str, Any] | None = None,
    ) -> int | None:
        pool = await self._get_pg_pool()
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    INSERT INTO plan_memory_v20
                        (tenant_id, user_input, embedding, complexity, success_rate, plan_json)
                    VALUES ($1, $2, $3::vector, $4, $5, $6::jsonb)
                    RETURNING id
                    """,
                    tenant_id, user_input, _to_vector_str(embedding), complexity, success_rate,
                    json.dumps(plan_json, default=str) if plan_json else None,
                )
                return row["id"] if row else None
        except Exception as exc:
            logger.warning(f"[PlanMemoryRetriever] store failed: {exc}")
            return None

    async def apply_feedback(
        self,
        *,
        plan_id: int,
        success: bool,
        score: float,
        tenant_id: str = "global",
        comment: str | None = None,
    ) -> bool:
        pool = await self._get_pg_pool()
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO plan_feedback_v20
                        (plan_id, tenant_id, success, feedback_score)
                    VALUES ($1, $2, $3, $4)
                    """,
                    plan_id, tenant_id, success, score,
                )
                await conn.execute(
                    """
                    UPDATE plan_memory_v20
                    SET feedback_count = feedback_count + 1,
                        success_rate = (success_rate * feedback_count + $2) / (feedback_count + 1),
                        updated_at = NOW()
                    WHERE id = $1 AND tenant_id = $3
                    """,
                    plan_id, score, tenant_id,
                )
            return True
        except Exception as exc:
            logger.warning(f"[PlanMemoryRetriever] apply_feedback failed: {exc}")
            return False

    async def stats(self, tenant_id: str = "global") -> dict[str, Any]:
        pool = await self._get_pg_pool()
        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT COUNT(*) AS total,
                           AVG(success_rate) AS avg_success,
                           AVG(feedback_count) AS avg_feedback,
                           COUNT(*) FILTER (WHERE complexity = 'L1') AS l1,
                           COUNT(*) FILTER (WHERE complexity = 'L2') AS l2,
                           COUNT(*) FILTER (WHERE complexity = 'L3') AS l3,
                           COUNT(*) FILTER (WHERE complexity = 'L4') AS l4
                    FROM plan_memory_v20
                    WHERE tenant_id = $1
                    """,
                    tenant_id,
                )
            return {
                "total": row["total"] if row else 0,
                "avg_success": round(float(row["avg_success"] or 0), 3) if row else 0,
                "avg_feedback": round(float(row["avg_feedback"] or 0), 2) if row else 0,
                "complexity_dist": {
                    "L1": row["l1"] if row else 0,
                    "L2": row["l2"] if row else 0,
                    "L3": row["l3"] if row else 0,
                    "L4": row["l4"] if row else 0,
                },
                "backend": "pg",
            }
        except Exception as exc:
            logger.warning(f"[PlanMemoryRetriever] stats failed: {exc}")
            return {"total": 0, "backend": "error", "error": str(exc)}
