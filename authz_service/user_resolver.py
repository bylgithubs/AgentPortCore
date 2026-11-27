from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Optional


@dataclass
class UserIdentity:
    uid: str
    role: str
    tenant_id: str
    is_active: bool


UserResolver = Callable[[str], Awaitable[UserIdentity | None]]


def make_pg_user_resolver() -> UserResolver:
    """基于 PG users 表解析用户身份 (authz-service 默认)."""

    async def resolve(uid: str) -> UserIdentity | None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AppUser
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            row = await db.execute(
                select(AppUser.uid, AppUser.role, AppUser.tenant_id, AppUser.is_active).where(
                    AppUser.uid == uid
                )
            )
            r = row.first()
        if not r:
            return None
        return UserIdentity(uid=r[0], role=r[1] or "", tenant_id=r[2] or "", is_active=bool(r[3]))

    return resolve
