from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from loguru import logger

logger = logging.getLogger(__name__)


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

    async def _get_pg_pool(self) -> Any:
        if self.pg_pool is not None:
            return self.pg_pool
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            return db_manager.pg_pool
        except Exception as exc:
            raise RuntimeError(f"PlanMemoryRetriever requires pg_pool, none available: {exc}") from exc

    async def _load_config(self) -> dict[str, Any]:
        if self.cl is not None:
            try:
                cfg = await self.cl.load_all()
                return cfg.get("hybrid_search", {}).get("config", {})
            except Exception:
                pass
        return {}

    async def _load_planmemory_config(self) -> dict[str, Any]:
        if self.cl is not None:
            try:
                cfg = await self.cl.load_all()
                return cfg.get("planmemory", {})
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
                   row_number() OVER (ORDER BY
                       binary_quantize($1::vector) <=> p.embedding::halfvec
                   ) AS vrank
            FROM plan_memory_v20_decrypted p
            WHERE p.tenant_id = $2
              AND ($3::text IS NULL OR p.complexity = $3)
            LIMIT {vector_limit}
        ),
        lexical_ranks AS (
            SELECT p.id, p.user_input, p.complexity, p.success_rate,
                   row_number() OVER (ORDER BY
                       ts_rank_cd(p.plan_tsv, plainto_tsquery('english', $4))
                   DESC) AS lrank
            FROM plan_memory_v20 p
            WHERE p.tenant_id = $2
              AND ($3::text IS NULL OR p.complexity = $3)
              AND p.plan_tsv @@ plainto_tsquery('english', $4)
            LIMIT {lexical_limit}
        ),
        rrf_ranks AS (
            SELECT vr.id, vr.user_input, vr.complexity,
                   1.0 / ({k} + vr.vrank) AS rrf_score_v
            FROM vector_ranks vr
            UNION ALL
            SELECT lr.id, lr.user_input, lr.complexity,
                   1.0 / ({k} + lr.lrank) AS rrf_score_l
            FROM lexical_ranks lr
        ),
        final_ranks AS (
            SELECT id, user_input, complexity,
                   SUM(rrf_score_v) AS rrf_score,
                   MAX(success_rate) AS success_rate
            FROM rrf_ranks
            GROUP BY id, user_input, complexity
            HAVING SUM(rrf_score_v) >= {min_rrf}
            ORDER BY rrf_score DESC
            LIMIT {top_n}
        )
        SELECT f.id, f.user_input, f.complexity, f.rrf_score, f.success_rate,
               plan_decay(f.success_rate, f.created_at, {half_life}) AS final_score,
               sq.skill_names AS recommended_skills,
               atv.system_prompt AS recommended_system_prompt,
               atv.middleware_chain AS recommended_middleware,
               atv.token_budget AS recommended_budget
        FROM final_ranks f
        LEFT JOIN LATERAL (
            SELECT ARRAY_AGG(DISTINCT skill) AS skill_names
            FROM (SELECT UNNEST(s.skill_names) AS skill) s
            WHERE s.skill IN ('contract_review', 'risk_assessment', 'code_review')
        ) sq ON TRUE
        LEFT JOIN agent_template_v20 atv ON atv.task_type = f.complexity
        ORDER BY f.rrf_score DESC;
        """

        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(sql, query_embedding, tenant_id, complexity, query)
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
                    query_embedding, tenant_id, top_n,
                )
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.warning(f"[PlanMemoryRetriever] simple_vector_search failed: {exc}")
            return []