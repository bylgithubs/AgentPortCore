from __future__ import annotations

import uuid
from datetime import UTC, datetime

from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import AppUser
from sqlalchemy import select


def _new_uid() -> str:
    return f"usr_{uuid.uuid4().hex[:24]}"


class UserRepository:
    async def get_by_id(self, user_id: int) -> AppUser | None:
        async with db_manager.read_session() as session:
            row = await session.execute(select(AppUser).where(AppUser.id == user_id))
            return row.scalar_one_or_none()

    async def get_by_uid(self, uid: str) -> AppUser | None:
        async with db_manager.read_session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            return row.scalar_one_or_none()

    async def get_by_email(self, email: str, tenant_id: str = "global") -> AppUser | None:
        async with db_manager.read_session() as session:
            row = await session.execute(
                select(AppUser).where(
                    AppUser.email == email,
                    AppUser.tenant_id == tenant_id,
                    AppUser.is_deleted.is_(False),
                )
            )
            return row.scalar_one_or_none()

    async def get_by_username(self, username: str, tenant_id: str = "global") -> AppUser | None:
        async with db_manager.read_session() as session:
            row = await session.execute(
                select(AppUser).where(
                    AppUser.username == username,
                    AppUser.tenant_id == tenant_id,
                    AppUser.is_deleted.is_(False),
                )
            )
            return row.scalar_one_or_none()

    async def create(
        self,
        *,
        username: str,
        email: str,
        password_hash: str,
        tenant_id: str = "global",
        role: str = "member",
    ) -> AppUser:
        now = datetime.now(UTC)
        user = AppUser(
            uid=_new_uid(),
            tenant_id=tenant_id,
            username=username,
            email=email,
            password_hash=password_hash,
            role=role,
            is_active=True,
            is_deleted=False,
            created_at=now,
            updated_at=now,
        )
        async with db_manager.session() as session:
            session.add(user)
            await session.commit()
            await session.refresh(user)
        return user

    async def update_last_login(self, user_id: int) -> None:
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.id == user_id))
            user = row.scalar_one_or_none()
            if user:
                user.last_login_at = datetime.now(UTC)
                await session.commit()