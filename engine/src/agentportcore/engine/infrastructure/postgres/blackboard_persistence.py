from __future__ import annotations

import uuid
from typing import Any

from agentportcore.engine.domain.dynamic.services.blackboard import execution_blackboard
from loguru import logger


class BlackboardPersistenceService:
    """Blackboard 自动持久化 + Memory merge

    - Blackboard 写入时自动 sync 到 PostgreSQL (run_blackboard_entries)
    - Run 结束后 merge 到 Semantic Memory（关键信息提炼）
    - 支持从 DB 恢复 Blackboard 状态（断点恢复场景）
    """

    def __init__(self) -> None:
        self._enabled = True
        self._write_subscribers: dict[str, Any] = {}

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    def attach_to_run(self, run_id: str) -> None:
        if run_id in self._write_subscribers:
            return

        def _on_write(key: str, value: Any, writer: str, version: int) -> None:
            if not self._enabled:
                return
            self._async_persist(run_id, key, value, writer, version)

        execution_blackboard.subscribe_all(run_id=run_id, callback=_on_write)
        self._write_subscribers[run_id] = _on_write
        logger.debug(f"BlackboardPersistenceService attached to run={run_id}")

    def _async_persist(self, run_id: str, key: str, value: Any, writer: str, version: int) -> None:
        try:
            import asyncio

            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self._persist(run_id, key, value, writer, version))
        except Exception:
            pass

    async def _persist(self, run_id: str, key: str, value: Any, writer: str, version: int) -> None:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            entry_id = f"bb_{uuid.uuid4().hex[:12]}"
            async with db_manager.get_connection() as conn:
                await conn.execute(
                    """
                    INSERT INTO run_blackboard_entries
                        (id, run_id, entry_key, entry_value, written_by, version, written_at)
                    VALUES ($1, $2, $3, $4, $5, $6, NOW())
                    ON CONFLICT (id) DO NOTHING
                    """,
                    entry_id,
                    run_id,
                    key,
                    str(value),
                    writer,
                    version,
                )
        except Exception as exc:
            logger.debug(f"Blackboard persist failed (non-critical): {exc}")

    async def merge_to_memory(self, run_id: str, agent_id: str | None = None) -> int:
        """Run 结束后将 Blackboard 关键信息 merge 到 Semantic Memory"""
        if not self._enabled:
            return 0

        try:
            entries = execution_blackboard.snapshot(run_id=run_id)
            if not entries:
                return 0

            from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

            merged = 0
            for key, entry_data in entries.items():
                try:
                    await memory_orchestrator.store_memory(
                        content=f"[Blackboard:{run_id}] {key} = {entry_data.get('value', '')}",
                        source=f"blackboard:{run_id}",
                        agent_id=agent_id,
                    )
                    merged += 1
                except Exception as exc:
                    logger.debug(f"Blackboard memory merge failed for {key}: {exc}")

            logger.info(f"Blackboard merged {merged} entries to memory for run={run_id}")
            return merged
        except Exception as exc:
            logger.warning(f"Blackboard merge_to_memory failed: {exc}")
            return 0

    async def restore_from_db(self, run_id: str) -> dict[str, Any]:
        """从 DB 恢复 Blackboard 状态（断点恢复）"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.get_connection() as conn:
                rows = await conn.fetch(
                    """
                    SELECT entry_key, entry_value, written_by, version
                    FROM run_blackboard_entries
                    WHERE run_id = $1
                    ORDER BY written_at ASC
                    """,
                    run_id,
                )

            restored: dict[str, Any] = {}
            for row in rows:
                import time as _time

                blackboard_entry = {
                    "value": row["entry_value"],
                    "written_by": row["written_by"],
                    "version": row["version"],
                    "written_at": _time.time(),
                }
                restored[row["entry_key"]] = blackboard_entry
                execution_blackboard.write(
                    run_id=run_id,
                    key=row["entry_key"],
                    value=row["entry_value"],
                    writer=row["written_by"],
                )

            logger.info(f"Blackboard restored {len(restored)} entries for run={run_id}")
            return restored
        except Exception as exc:
            logger.warning(f"Blackboard restore failed: {exc}")
            return {}

    def detach_from_run(self, run_id: str) -> None:
        self._write_subscribers.pop(run_id, None)


blackboard_persistence = BlackboardPersistenceService()
