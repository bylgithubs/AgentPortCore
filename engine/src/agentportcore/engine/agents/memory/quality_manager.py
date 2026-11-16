from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger


class MemoryQualityManager:
    """记忆质量管理器：时间衰减 + 质量评分 + 自动归档。"""

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def run_decay(self) -> dict[str, int]:
        """对所有记忆执行质量衰减，归档低于阈值的记忆。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        half_life = settings.memory_decay_half_life_days
        archive_threshold = settings.memory_quality_archive_threshold

        decayed = 0
        archived = 0

        try:
            decayed_semantic, archived_semantic = await self._decay_semantic(half_life, archive_threshold)
            decayed += decayed_semantic
            archived += archived_semantic
        except Exception as exc:
            logger.debug(f"semantic decay failed: {exc}")

        try:
            decayed_proc, archived_proc = await self._decay_procedural(half_life, archive_threshold)
            decayed += decayed_proc
            archived += archived_proc
        except Exception as exc:
            logger.debug(f"procedural decay failed: {exc}")

        logger.info(f"memory decay: decayed={decayed}, archived={archived}")
        return {"decayed": decayed, "archived": archived}

    async def _decay_semantic(self, half_life_days: float, threshold: float) -> tuple[int, int]:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from sqlalchemy import select, text

        db = get_database()
        now = datetime.now(UTC)
        decayed = 0
        archived = 0

        async with db.session(uid=self._uid) as session:
            result = await session.execute(
                text(
                    """
                    SELECT id, quality_score, created_at
                    FROM agent_memory_entries
                    WHERE kind = 'semantic' AND is_archived = FALSE
                    """
                )
            )
            for row in result.mappings().all():
                created_at = row["created_at"]
                if isinstance(created_at, str):
                    created_at = datetime.fromisoformat(created_at)
                age_days = (now - created_at).total_seconds() / 86400
                decay_factor = math.exp(-age_days / half_life_days * math.log(2))
                new_score = float(row["quality_score"]) * decay_factor

                await session.execute(
                    text(
                        "UPDATE agent_memory_entries SET quality_score = :s WHERE id = :id"
                    ),
                    {"s": new_score, "id": row["id"]},
                )
                decayed += 1

                if new_score < threshold:
                    await session.execute(
                        text(
                            "UPDATE agent_memory_entries SET is_archived = TRUE WHERE id = :id"
                        ),
                        {"id": row["id"]},
                    )
                    archived += 1
            await session.commit()
        return decayed, archived

    async def _decay_procedural(self, half_life_days: float, threshold: float) -> tuple[int, int]:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from sqlalchemy import text

        db = get_database()
        now = datetime.now(UTC)
        decayed = 0
        archived = 0

        async with db.session(uid=self._uid) as session:
            result = await session.execute(
                text(
                    """
                    SELECT id, quality_score, created_at
                    FROM agent_procedural_entries
                    WHERE is_archived = FALSE
                    """
                )
            )
            for row in result.mappings().all():
                created_at = row["created_at"]
                if isinstance(created_at, str):
                    created_at = datetime.fromisoformat(created_at)
                age_days = (now - created_at).total_seconds() / 86400
                decay_factor = math.exp(-age_days / half_life_days * math.log(2))
                new_score = float(row["quality_score"]) * decay_factor

                await session.execute(
                    text(
                        "UPDATE agent_procedural_entries SET quality_score = :s WHERE id = :id"
                    ),
                    {"s": new_score, "id": row["id"]},
                )
                decayed += 1

                if new_score < threshold:
                    await session.execute(
                        text(
                            "UPDATE agent_procedural_entries SET is_archived = TRUE WHERE id = :id"
                        ),
                        {"id": row["id"]},
                    )
                    archived += 1
            await session.commit()
        return decayed, archived