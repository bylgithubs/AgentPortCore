from __future__ import annotations

from typing import Any

from loguru import logger


class MemoryDedupService:
    """记忆去重服务：基于向量相似度阈值判断重复。"""

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def is_duplicate(
        self, content: str, *, memory_type: str = "semantic", threshold: float | None = None
    ) -> tuple[bool, str | None]:
        """检查 content 是否与已有记忆重复。

        返回 (is_duplicate, existing_id)。
        """
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        threshold = threshold if threshold is not None else settings.memory_dedup_threshold

        try:
            from agentportcore.engine.application.deps import embeddings
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from sqlalchemy import text

            embs = await embeddings.embed([content])
            if not embs:
                return False, None
            qvec = [float(v) for v in embs[0]]
        except Exception as exc:
            logger.debug(f"dedup embed failed: {exc}")
            return False, None

        try:
            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                if memory_type == "semantic":
                    sql = text(
                        """
                        SELECT id, (1 - (embedding <=> :qvec)) AS sim
                        FROM agent_memory_entries
                        WHERE kind = 'semantic' AND is_archived = FALSE
                          AND embedding IS NOT NULL
                          AND (1 - (embedding <=> :qvec)) >= :threshold
                        ORDER BY embedding <=> :qvec
                        LIMIT 1
                        """
                    )
                elif memory_type == "episodic":
                    sql = text(
                        """
                        SELECT id, (1 - (embedding <=> :qvec)) AS sim
                        FROM episodic_memory_entries
                        WHERE embedding IS NOT NULL
                          AND (1 - (embedding <=> :qvec)) >= :threshold
                        ORDER BY embedding <=> :qvec
                        LIMIT 1
                        """
                    )
                else:
                    sql = text(
                        """
                        SELECT id, (1 - (embedding <=> :qvec)) AS sim
                        FROM agent_procedural_entries
                        WHERE is_archived = FALSE
                          AND embedding IS NOT NULL
                          AND (1 - (embedding <=> :qvec)) >= :threshold
                        ORDER BY embedding <=> :qvec
                        LIMIT 1
                        """
                    )
                result = await session.execute(sql, {"qvec": qvec, "threshold": threshold})
                row = result.mappings().first()
                if row:
                    return True, row["id"]
        except Exception as exc:
            logger.debug(f"dedup query failed: {exc}")
        return False, None