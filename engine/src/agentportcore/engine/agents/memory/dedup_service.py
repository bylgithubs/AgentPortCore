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
        if not settings.memory_dedup_enabled:
            return False, None
        threshold = threshold if threshold is not None else settings.memory_dedup_threshold

        try:
            from agentportcore.engine.application.deps import embeddings
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            embs = await embeddings.embed([content])
            if not embs:
                return False, None
            qvec = [float(v) for v in embs[0]]
        except Exception as exc:
            logger.debug(f"dedup embed failed: {exc}")
            return False, None

        try:
            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                if memory_type == "semantic":
                    sql = text(
                        """
                        SELECT id, (1 - (embedding <=> CAST(:qvec AS vector))) AS sim
                        FROM agent_memory_entries
                        WHERE uid = :uid AND kind = 'semantic' AND is_archived = FALSE
                          AND embedding IS NOT NULL
                          AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                        ORDER BY embedding <=> CAST(:qvec AS vector)
                        LIMIT 1
                        """
                    )
                elif memory_type == "episodic":
                    sql = text(
                        """
                        SELECT id, (1 - (embedding <=> CAST(:qvec AS vector))) AS sim
                        FROM episodic_memory_entries
                        WHERE uid = :uid AND embedding IS NOT NULL
                          AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                        ORDER BY embedding <=> CAST(:qvec AS vector)
                        LIMIT 1
                        """
                    )
                else:
                    sql = text(
                        """
                        SELECT id, (1 - (embedding <=> CAST(:qvec AS vector))) AS sim
                        FROM agent_procedural_entries
                        WHERE uid = :uid AND is_archived = FALSE
                          AND embedding IS NOT NULL
                          AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                        ORDER BY embedding <=> CAST(:qvec AS vector)
                        LIMIT 1
                        """
                    )
                result = await session.execute(sql, {"qvec": str(qvec), "threshold": threshold, "uid": self._uid})
                row = result.mappings().first()
                if row:
                    return True, row["id"]
        except Exception as exc:
            logger.debug(f"dedup query failed: {exc}")
        return False, None

    async def find_similar(
        self, content: str, *, memory_type: str = "semantic", threshold: float | None = None
    ) -> list[dict[str, Any]]:
        """返回相似记忆列表，按相似度降序。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        threshold = threshold if threshold is not None else settings.memory_dedup_threshold

        try:
            from agentportcore.engine.application.deps import embeddings
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            embs = await embeddings.embed([content])
            if not embs:
                return []
            qvec = [float(v) for v in embs[0]]

            table_map = {
                "semantic": "agent_memory_entries",
                "episodic": "episodic_memory_entries",
                "procedural": "agent_procedural_entries",
            }
            table = table_map.get(memory_type, "agent_memory_entries")
            content_col = "value AS content" if memory_type == "semantic" else "content"

            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                sql = text(
                    f"""
                    SELECT id, {content_col}, (1 - (embedding <=> CAST(:qvec AS vector))) AS sim
                    FROM {table}
                    WHERE uid = :uid AND is_archived = FALSE AND embedding IS NOT NULL
                      AND (1 - (embedding <=> CAST(:qvec AS vector))) >= :threshold
                    ORDER BY embedding <=> CAST(:qvec AS vector)
                    LIMIT 10
                    """
                )
                result = await session.execute(sql, {"qvec": str(qvec), "threshold": threshold, "uid": self._uid})
                return [dict(r) for r in result.mappings().all()]
        except Exception as exc:
            logger.debug(f"find_similar failed: {exc}")
            return []

    async def store_or_update(self, entry: dict[str, Any]) -> str:
        """若已存在相似记忆则更新（提升 confidence/quality），否则新建。返回记忆 ID。"""
        memory_type = entry.get("memory_type", "semantic")
        content = entry.get("content", "")
        is_dup, dup_id = await self.is_duplicate(content, memory_type=memory_type)

        if is_dup and dup_id:
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager
                from sqlalchemy import text

                table_map = {
                    "semantic": "agent_memory_entries",
                    "episodic": "episodic_memory_entries",
                    "procedural": "agent_procedural_entries",
                }
                table = table_map.get(memory_type, "agent_memory_entries")
                db = db_manager
                async with db.write_session(uid=self._uid) as session:
                    await session.execute(
                        text(
                            f"UPDATE {table} SET confidence = GREATEST(confidence, :conf), "
                            f"quality_score = GREATEST(quality_score, :qs), "
                            f"last_accessed_at = now() WHERE id = :id"
                        ),
                        {
                            "conf": entry.get("confidence", 0.6),
                            "qs": entry.get("quality_score", 0.5),
                            "id": dup_id,
                        },
                    )
                return dup_id
            except Exception as exc:
                logger.debug(f"store_or_update update failed: {exc}")
                return dup_id

        if memory_type == "procedural":
            from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore

            return await ProceduralMemoryStore(uid=self._uid).store(
                content=content,
                trigger=entry.get("trigger"),
                scope=entry.get("scope", "agent"),
                agent_slug=entry.get("agent_slug"),
            )
        if memory_type == "episodic":
            from agentportcore.engine.agents.memory.episodic_store import EpisodicMemoryStore

            return await EpisodicMemoryStore(uid=self._uid).store(
                title=entry.get("title", ""),
                content=content,
                scene_tags=entry.get("scene_tags", []),
                outcome=entry.get("outcome"),
                agent_slug=entry.get("agent_slug"),
            )
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        return await SemanticMemoryStore(uid=self._uid).store(
            content=content,
            source=entry.get("source", "dedup_service"),
            scope=entry.get("scope", "user"),
            confidence=entry.get("confidence", 0.6),
            agent_slug=entry.get("agent_slug"),
        )


memory_dedup_service = MemoryDedupService()