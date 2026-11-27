from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException, status

if TYPE_CHECKING:
    from collections.abc import Iterable


async def _is_trusted(uid: str, capability: str, resource_id: str) -> bool:
    """7.7.3/7.7.7 内部服务账号绕过判定: uid 在白名单 且 capability 在允许 scope 内才放行, 每次绕过写审计 (fail-close 收紧)。"""
    try:
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if uid not in (settings.internal_service_uids or []):
            return False
        if capability not in (settings.internal_service_allowed_capabilities or []):
            return False
    except Exception:
        return False
    try:
        from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger

        audit_logger.log(
            action="internal_service_bypass",
            resource_type="kb",
            resource_id=resource_id,
            actor_id=uid,
            metadata={"capability": capability, "scope_granted": capability},
            is_security_event=True,
        )
    except Exception:
        pass
    return True


async def _resolve_user_tenant(uid: str) -> str:
    try:
        from sqlalchemy import select
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AppUser

        async with db_manager.read_session() as db:
            row = await db.execute(select(AppUser.tenant_id).where(AppUser.uid == uid))
            return row.scalar_one_or_none() or ""
    except Exception:
        return ""


async def require_kb_access(kb_id: str, uid: str, *, capability: str = "read") -> None:
    if await _is_trusted(uid, capability, kb_id):
        return
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    tenant_id = await _resolve_user_tenant(uid)
    ok = await get_permission_adapter().authorize(
        "kb", kb_id, uid, action=capability, tenant_id=tenant_id
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"insufficient knowledge base permission (need {capability})",
        )


async def filter_kbs_by_access(kb_ids: Iterable[str], uid: str, *, capability: str = "read") -> list[str]:
    id_list = list(kb_ids)
    if not id_list:
        return []
    if await _is_trusted(uid, capability, f"filter:{len(id_list)}"):
        return id_list
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    tenant_id = await _resolve_user_tenant(uid)
    return await get_permission_adapter().filter_readable(
        "kb", id_list, uid, action=capability, tenant_id=tenant_id
    )


async def batch_check_kb_access(kb_ids: Iterable[str], uid: str, *, capability: str = "read") -> dict[str, bool]:
    id_list = list(kb_ids)
    if not id_list:
        return {}
    if await _is_trusted(uid, capability, f"batch:{len(id_list)}"):
        return dict.fromkeys(id_list, True)

    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    adapter = get_permission_adapter()
    tenant_id = await _resolve_user_tenant(uid)
    result: dict[str, bool] = {}
    for kb_id in id_list:
        result[kb_id] = await adapter.authorize(
            "kb", kb_id, uid, action=capability, tenant_id=tenant_id
        )
    return result