from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger


class MemoryQualityService:
    """记忆质量管理：使用次数奖励、忽略惩罚、时间衰减、自动归档。

    规则：
    - 每次被 LLM 实际使用：quality + 0.1（上限 1.0）
    - 每次被检索但未采纳：quality - 0.05（下限 0.1）
    - 长期未访问：按半衰期指数衰减
    - quality < archive_threshold：自动归档
    """

    def __init__(
        self,
        decay_half_life_days: float = 30.0,
        archive_threshold: float = 0.2,
        boost_on_use: float = 0.1,
        penalty_on_ignore: float = 0.05,
    ) -> None:
        self._decay_half_life_days = decay_half_life_days
        self._archive_threshold = archive_threshold
        self._boost_on_use = boost_on_use
        self._penalty_on_ignore = penalty_on_ignore

    async def on_memory_used(self, memory_id: str, *, memory_type: str = "semantic") -> None:
        """LLM 实际采纳某条记忆 → quality + boost，access_count +1。"""
        try:
            from agentportcore.engine.config.settings import get_settings
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            settings = get_settings()
            boost = settings.memory_quality_boost_on_use
            table = self._table_for(memory_type)
            if not table:
                return
            db = db_manager
            async with db.write_session(uid="quality_service") as session:
                await session.execute(
                    text(
                        f"UPDATE {table} SET quality_score = LEAST(1.0, quality_score + :boost), "
                        f"access_count = access_count + 1, last_accessed_at = now() WHERE id = :id"
                    ),
                    {"boost": boost, "id": memory_id},
                )
        except Exception as exc:
            logger.debug(f"on_memory_used failed: {exc}")

    async def on_memory_ignored(self, memory_id: str, *, memory_type: str = "semantic") -> None:
        """检索到但未采纳 → quality - penalty，更新 last_accessed_at。"""
        try:
            from agentportcore.engine.config.settings import get_settings
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            settings = get_settings()
            penalty = settings.memory_quality_penalty_on_ignore
            table = self._table_for(memory_type)
            if not table:
                return
            db = db_manager
            async with db.write_session(uid="quality_service") as session:
                await session.execute(
                    text(
                        f"UPDATE {table} SET quality_score = GREATEST(0.1, quality_score - :penalty), "
                        f"last_accessed_at = now() WHERE id = :id"
                    ),
                    {"penalty": penalty, "id": memory_id},
                )
        except Exception as exc:
            logger.debug(f"on_memory_ignored failed: {exc}")

    @staticmethod
    def _table_for(memory_type: str) -> str | None:
        return {
            "semantic": "agent_memory_entries",
            "procedural": "agent_procedural_entries",
            "episodic": "episodic_memory_entries",
        }.get(memory_type)

    def decay_score(self, quality_score: float, last_accessed_at: datetime | None) -> float:
        if last_accessed_at is None:
            return quality_score
        now = datetime.now(timezone.utc)
        days_since = (now - last_accessed_at).total_seconds() / 86400.0
        half_life = max(0.1, self._decay_half_life_days)
        factor = 0.5 ** (days_since / half_life)
        return max(0.0, quality_score * factor)

    def should_archive(self, quality_score: float) -> bool:
        return quality_score < self._archive_threshold

    async def decay_all(self) -> dict[str, Any]:
        """对所有未归档记忆执行衰减 + 归档（覆盖 semantic / procedural / episodic 三类）。"""
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from sqlalchemy import text

        settings = get_settings()
        half_life = settings.memory_decay_half_life_days
        archive_threshold = settings.memory_quality_archive_threshold

        tables = [
            ("agent_memory_entries", "semantic", "value"),
            ("agent_procedural_entries", "procedural", "content"),
            ("episodic_memory_entries", "episodic", "content"),
        ]

        archived_count = 0
        try:
            from agentportcore.engine.agents.memory.audit_service import MemoryAuditService

            db = db_manager
            audit = MemoryAuditService()
            async with db.write_session(uid="quality_service") as session:
                for table, mem_type, content_col in tables:
                    decay_sql = text(
                        f"""
                        UPDATE {table}
                        SET quality_score = GREATEST(0.0, quality_score * 0.5 ^ (
                            EXTRACT(EPOCH FROM (now() - COALESCE(last_accessed_at, created_at))) / 86400.0
                            / :half_life
                        ))
                        WHERE is_archived = FALSE
                        """
                    )
                    await session.execute(decay_sql, {"half_life": half_life})

                    select_to_archive_sql = text(
                        f"""
                        SELECT id, {content_col} AS content, quality_score
                        FROM {table}
                        WHERE is_archived = FALSE AND quality_score < :threshold
                        """
                    )
                    archive_sql = text(
                        f"""
                        UPDATE {table}
                        SET is_archived = TRUE, archived_at = now()
                        WHERE is_archived = FALSE AND quality_score < :threshold
                        """
                    )

                    to_archive = (await session.execute(
                        select_to_archive_sql, {"threshold": archive_threshold}
                    )).mappings().all()

                    result = await session.execute(archive_sql, {"threshold": archive_threshold})
                    archived_count += result.rowcount or 0

                    for row in to_archive:
                        try:
                            await audit.log(
                                memory_id=str(row["id"]),
                                memory_type=mem_type,
                                action="archive",
                                old_value=str(row.get("content", ""))[:500],
                                new_value="",
                                source="quality_service",
                                operator_uid="quality_service",
                            )
                        except Exception as audit_exc:
                            logger.debug(f"audit log for archive failed: {audit_exc}")
        except Exception as exc:
            logger.debug(f"decay_all failed: {exc}")

        logger.info(f"memory decay_all complete, archived={archived_count}")
        return {"archived": archived_count}


memory_quality_service = MemoryQualityService()