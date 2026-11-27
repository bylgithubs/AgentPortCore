from __future__ import annotations

from typing import Any

from sqlalchemy import select

from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import AuditLog


class AuditRepository:
    """7.9 权限审计落库: 追加写 (无 update/delete), 查询受 audit:view 保护."""

    async def insert(
        self,
        *,
        event_type: str,
        tenant_id: str = "global",
        uid: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        action: str | None = None,
        result: str | None = None,
        layer: str | None = None,
        metadata: dict[str, Any] | None = None,
        ip: str | None = None,
    ) -> None:
        async with db_manager.session() as session:
            row = AuditLog(
                event_type=event_type,
                tenant_id=tenant_id or "global",
                uid=uid,
                resource_type=resource_type,
                resource_id=resource_id,
                action=action,
                result=result,
                layer=layer,
                metadata_json=metadata or None,
                ip=ip,
            )
            session.add(row)
            await session.commit()

    async def list(
        self,
        *,
        tenant_id: str | None = None,
        uid: str | None = None,
        event_type: str | None = None,
        layer: str | None = None,
        resource_type: str | None = None,
        action: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[AuditLog], int]:
        limit = max(1, min(limit, 500))
        async with db_manager.read_session() as session:
            stmt = select(AuditLog)
            if tenant_id:
                stmt = stmt.where(AuditLog.tenant_id == tenant_id)
            if uid:
                stmt = stmt.where(AuditLog.uid == uid)
            if event_type:
                stmt = stmt.where(AuditLog.event_type == event_type)
            if layer:
                stmt = stmt.where(AuditLog.layer == layer)
            if resource_type:
                stmt = stmt.where(AuditLog.resource_type == resource_type)
            if action:
                stmt = stmt.where(AuditLog.action == action)
            count_stmt = select(AuditLog.id).with_only_columns(AuditLog.id)
            # 用同条件计数
            from sqlalchemy import func

            cnt_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
            total = (await session.execute(cnt_stmt)).scalar_one()
            stmt = stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return list(rows), total