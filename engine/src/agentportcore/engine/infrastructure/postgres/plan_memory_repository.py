from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC
from typing import Any

from agentportcore.engine.infrastructure.postgres.database import DatabaseManager
from agentportcore.engine.infrastructure.postgres.models import PlanMemoryEntryORM
from sqlalchemy import select, text

logger = logging.getLogger(__name__)


class PlanMemoryRepository:
    """Phase 5: PlanMemory pgvector 持久化仓库.

    负责将 PlanMemoryEntry 存入 PostgreSQL + pgvector,
    并支持 cosine_distance (<=>) 向量检索.
    """

    def __init__(self, db: DatabaseManager, *, tenant_id: str = "default") -> None:
        self._db = db
        self._tenant_id = tenant_id

    async def store(
        self,
        *,
        user_query: str,
        query_embedding: list[float] | None,
        dag_plan_json: str,
        complexity_level: str,
        plan_type: str,
        primary_agent: str,
        sub_agents: list[str],
        success: bool,
        total_latency_ms: float,
        wave_count: int,
        node_count: int,
    ) -> str:
        row = PlanMemoryEntryORM(
            id=uuid.uuid4().hex[:16],
            tenant_id=self._tenant_id,
            user_query=user_query,
            query_embedding=query_embedding,
            dag_plan_json=dag_plan_json,
            complexity_level=complexity_level,
            plan_type=plan_type,
            primary_agent=primary_agent,
            sub_agents=json.dumps(sub_agents),
            success=success,
            total_latency_ms=total_latency_ms,
            wave_count=wave_count,
            node_count=node_count,
        )
        async with self._db.session() as sess:
            sess.add(row)
            await sess.commit()
        return row.id

    async def find_similar(
        self,
        *,
        query_embedding: list[float],
        top_k: int = 3,
        min_similarity: float = 0.3,
        require_success: bool = True,
    ) -> list[dict[str, Any]]:
        async with self._db.read_session() as sess:
            vector_str = f"[{','.join(str(x) for x in query_embedding[:384])}]"
            sql = text(
                """
                SELECT id, user_query, dag_plan_json, complexity_level, plan_type,
                       primary_agent, sub_agents, success, total_latency_ms,
                       wave_count, node_count, created_at,
                       1.0 - (query_embedding <=> :vec) AS cosine_sim
                FROM plan_memory_entries
                WHERE tenant_id = :tenant_id
                  AND query_embedding IS NOT NULL
                  AND (:require_success IS FALSE OR success IS TRUE)
                ORDER BY query_embedding <=> :vec
                LIMIT :limit
                """
            )
            rows_result = await sess.execute(
                sql,
                {
                    "vec": vector_str,
                    "tenant_id": self._tenant_id,
                    "require_success": require_success,
                    "limit": top_k * 5,
                },
            )
            raw_rows = rows_result.fetchall()

        scored: list[tuple[float, Any]] = []
        for row in raw_rows:
            cosine_sim = row._mapping["cosine_sim"]
            if cosine_sim is None:
                continue
            try:
                created_at = row._mapping["created_at"]
                if created_at is not None:
                    age_hours = (created_at.timestamp() - __import__("time").time()) / 3600
                else:
                    age_hours = 0.0
            except Exception:
                age_hours = 0.0
            decay = max(0.3, 1.0 - age_hours / 720.0)
            final_score = cosine_sim * decay
            if final_score >= min_similarity:
                scored.append((final_score, row))

        scored.sort(key=lambda x: x[0], reverse=True)
        results: list[dict[str, Any]] = []
        for final_score, row in scored[:top_k]:
            m = row._mapping
            try:
                sub_agents = json.loads(m["sub_agents"]) if isinstance(m["sub_agents"], str) else (m["sub_agents"] or [])
            except Exception:
                sub_agents = []
            created_at = m["created_at"]
            results.append({
                "plan_id": m["id"],
                "user_query": m["user_query"],
                "dag_plan_json": m["dag_plan_json"],
                "complexity_level": m["complexity_level"],
                "plan_type": m["plan_type"],
                "primary_agent": m["primary_agent"],
                "sub_agents": sub_agents,
                "success": m["success"],
                "total_latency_ms": m["total_latency_ms"],
                "wave_count": m["wave_count"],
                "node_count": m["node_count"],
                "created_at": created_at.isoformat() if created_at else None,
                "similarity": round(final_score, 4),
            })
        return results

    async def delete_before(self, *, cutoff_ts: float) -> int:
        from datetime import datetime, timezone
        cutoff = datetime.fromtimestamp(cutoff_ts, tz=UTC)
        async with self._db.session() as sess:
            result = await sess.execute(
                select(PlanMemoryEntryORM.id).where(
                    PlanMemoryEntryORM.created_at < cutoff,
                    PlanMemoryEntryORM.tenant_id == self._tenant_id,
                )
            )
            ids = [r[0] for r in result.all()]
            if ids:
                from sqlalchemy import delete
                await sess.execute(
                    delete(PlanMemoryEntryORM).where(PlanMemoryEntryORM.id.in_(ids))
                )
                await sess.commit()
        return len(ids)
