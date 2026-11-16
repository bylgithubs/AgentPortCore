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
        action: str | None = None,
        memory_type: str,
        memory_id: str | None = None,
        old_value: str | None = None,
        new_value: str | None = None,
        source: str = "manual",
        operator_uid: str | None = None,
        run_id: str | None = None,
        operation: str | None = None,
        content_snapshot: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """记录记忆操作审计日志。

        支持新旧两套参数：
        - 新参数：action / old_value / new_value / source / operator_uid / run_id
        - 兼容参数：operation（映射到 action）/ content_snapshot（映射到 new_value）
        """
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import MemoryAuditLog

            final_action = action or operation or "update"
            final_new_value = new_value
            if final_new_value is None and content_snapshot:
                final_new_value = content_snapshot[:2000]

            db = get_database()
            async with db.session(uid=self._uid) as session:
                log_entry = MemoryAuditLog(
                    memory_type=memory_type,
                    memory_id=memory_id or "",
                    action=final_action,
                    old_value=old_value,
                    new_value=final_new_value,
                    source=source,
                    operator_uid=operator_uid or self._uid,
                    run_id=run_id,
                )
                session.add(log_entry)
                await session.commit()
        except Exception as exc:
            logger.debug(f"memory audit log failed: {exc}")