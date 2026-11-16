from __future__ import annotations

from typing import Any

from loguru import logger


class MemoryAuditService:
    """记忆操作审计服务，记录所有记忆操作到 memory_audit_logs 表。"""

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def log(
        self,
        *,
        operation: str,
        memory_type: str,
        memory_id: str | None = None,
        content_snapshot: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import MemoryAuditLog

            db = get_database()
            async with db.session(uid=self._uid) as session:
                log_entry = MemoryAuditLog(
                    uid=self._uid,
                    operation=operation,
                    memory_type=memory_type,
                    memory_id=memory_id,
                    content_snapshot=(content_snapshot or "")[:2000],
                    extra_metadata=extra or {},
                )
                session.add(log_entry)
                await session.commit()
        except Exception as exc:
            logger.debug(f"memory audit log failed: {exc}")