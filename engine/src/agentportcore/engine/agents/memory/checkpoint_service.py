from __future__ import annotations

from typing import Any

from loguru import logger


class WorkingMemoryCheckpointService:
    """工作记忆 Checkpoint：复用 AgentRun.execution_tree JSONB，不新增存储。"""

    CHECKPOINT_KEY = "working_memory_snapshot"

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def save_checkpoint(
        self,
        *,
        run_id: str,
        conversation_thread_id: str,
        snapshot: dict[str, Any],
    ) -> None:
        try:
            from agentportcore.engine.config.settings import get_settings

            settings = get_settings()
            if not settings.memory_checkpoint_enabled:
                return

            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import AgentRun
            from sqlalchemy import select

            db = get_database()
            async with db.write_session(uid=self._uid) as session:
                result = await session.execute(
                    select(AgentRun).where(AgentRun.id == run_id)
                )
                run = result.scalar_one_or_none()
                if run is None:
                    logger.debug(f"save_checkpoint: run {run_id} not found")
                    return
                tree = run.execution_tree or {}
                tree[self.CHECKPOINT_KEY] = {
                    "conversation_thread_id": conversation_thread_id,
                    "working_memory": snapshot,
                }
                run.execution_tree = tree
        except Exception as exc:
            logger.debug(f"save working memory checkpoint failed: {exc}")

    async def get_checkpoint(self, run_id: str) -> dict[str, Any] | None:
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import AgentRun
            from sqlalchemy import select

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    select(AgentRun).where(AgentRun.id == run_id)
                )
                run = result.scalar_one_or_none()
                if run is None:
                    return None
                tree = run.execution_tree or {}
                cp = tree.get(self.CHECKPOINT_KEY)
                if not cp:
                    return None
                return cp.get("working_memory")
        except Exception as exc:
            logger.debug(f"get working memory checkpoint failed: {exc}")
            return None


working_memory_checkpoint = WorkingMemoryCheckpointService()