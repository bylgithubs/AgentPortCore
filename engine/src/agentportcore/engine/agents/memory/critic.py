from __future__ import annotations

import json
from typing import Any

from loguru import logger

CRITIC_SYSTEM_PROMPT = """你是一个记忆质量审查员。评估给定记忆条目的质量，判断其是否应保留、归档或删除。

输入是一条记忆（JSON），输出是审查结果 JSON：
{
  "action": "keep | archive | delete",
  "quality_score": 0.0-1.0,
  "reason": "简短理由"
}

评估标准：
- 真实性：内容是否准确、可验证
- 时效性：是否仍然有效，是否有过期风险
- 重要性：对未来任务的价值
- 唯一性：是否与其他记忆重复
"""


class MemoryCritic:
    """LLM 驱动的记忆质量审查，定期巡检低质量/长期未访问记忆。"""

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def review(self, memory_entry: dict[str, Any]) -> dict[str, Any]:
        from agentportcore.engine.application import deps
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if not settings.memory_critic_enabled:
            return {"action": "keep", "quality_score": memory_entry.get("quality_score", 0.5), "reason": "critic disabled"}

        try:
            model = settings.memory_critic_llm_model or settings.default_llm_model
            llm = deps.llm_gateway

            response = await llm.chat(
                messages=[
                    {"role": "system", "content": CRITIC_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(memory_entry, ensure_ascii=False, default=str)},
                ],
                model=model,
                temperature=0.1,
            )

            from agentportcore.engine.agents.memory._llm_text import extract_llm_text

            text = extract_llm_text(response).strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
            result = json.loads(text)
            return {
                "action": result.get("action", "keep"),
                "quality_score": float(result.get("quality_score", memory_entry.get("quality_score", 0.5))),
                "reason": result.get("reason", ""),
            }
        except Exception as exc:
            logger.debug(f"memory critic review failed: {exc}")
            return {
                "action": "keep",
                "quality_score": memory_entry.get("quality_score", 0.5),
                "reason": f"critic error: {exc}",
            }

    async def review_batch(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        batch_size = settings.memory_critic_batch_size
        results = []
        for i in range(0, len(entries), batch_size):
            batch = entries[i:i + batch_size]
            for entry in batch:
                results.append(await self.review(entry))
        return results

    async def review_low_quality(self, limit: int = 100) -> list[dict[str, Any]]:
        """批量审查低质量记忆，标记为归档/删除。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        threshold = settings.memory_critic_review_threshold
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    text(
                        """
                        SELECT id, name, value AS content, quality_score, confidence, source
                        FROM agent_memory_entries
                        WHERE uid = :uid AND is_archived = FALSE AND quality_score < :threshold
                        ORDER BY quality_score ASC
                        LIMIT :limit
                        """
                    ),
                    {"uid": self._uid, "threshold": threshold, "limit": limit},
                )
                entries = [dict(r) for r in result.mappings().all()]
        except Exception as exc:
            logger.debug(f"review_low_quality query failed: {exc}")
            return []

        if not entries:
            return []

        reviewed: list[dict[str, Any]] = []
        for entry in entries:
            try:
                verdict = await self.review(entry)
                if verdict.get("action") in ("archive", "delete"):
                    try:
                        from agentportcore.engine.infrastructure.postgres.database import db_manager
                        from sqlalchemy import text

                        db = db_manager
                        async with db.session(uid=self._uid) as session:
                            await session.execute(
                                text(
                                    "UPDATE agent_memory_entries SET is_archived = TRUE "
                                    "WHERE id = :id"
                                ),
                                {"id": entry["id"]},
                            )
                    except Exception as exc:
                        logger.debug(f"critic archive failed: {exc}")
                reviewed.append({"memory_id": entry["id"], **verdict})
            except Exception as exc:
                logger.debug(f"critic review entry failed: {exc}")
        return reviewed


memory_critic = MemoryCritic()
