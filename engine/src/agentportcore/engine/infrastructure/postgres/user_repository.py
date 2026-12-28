from __future__ import annotations

import uuid
from datetime import UTC, datetime

from agentportcore.engine.domain.value_objects.roles import validate_role
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import AppUser
from sqlalchemy import func, select, update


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

    async def find_by_identifier(
        self, identifier: str, tenant_id: str = "global", app_id: str | None = None
    ) -> AppUser | None:
        """通过用户名/邮箱/手机号查找用户 (登录时自动识别)."""
        repo = UserRepository()
        user = await repo.get_by_username(identifier, tenant_id, app_id=app_id)
        if user:
            return user
        user = await repo.get_by_email(identifier, tenant_id, app_id=app_id)
        if user:
            return user
        return await repo.get_by_phone(identifier, tenant_id, app_id=app_id)

    async def get_by_email(
        self, email: str, tenant_id: str = "global", app_id: str | None = None
    ) -> AppUser | None:
        async with db_manager.read_session() as session:
            stmt = select(AppUser).where(
                AppUser.email == email,
                AppUser.tenant_id == tenant_id,
                AppUser.is_deleted.is_(False),
            )
            if app_id is not None:
                stmt = stmt.where(AppUser.app_id == app_id)
            row = await session.execute(stmt)
            return row.scalar_one_or_none()

    async def get_by_username(
        self, username: str, tenant_id: str = "global", app_id: str | None = None
    ) -> AppUser | None:
        async with db_manager.read_session() as session:
            stmt = select(AppUser).where(
                AppUser.username == username,
                AppUser.tenant_id == tenant_id,
                AppUser.is_deleted.is_(False),
            )
            if app_id is not None:
                stmt = stmt.where(AppUser.app_id == app_id)
            row = await session.execute(stmt)
            return row.scalar_one_or_none()

    async def get_by_phone(
        self, phone: str, tenant_id: str = "global", app_id: str | None = None
    ) -> AppUser | None:
        async with db_manager.read_session() as session:
            stmt = select(AppUser).where(
                AppUser.phone == phone,
                AppUser.tenant_id == tenant_id,
                AppUser.is_deleted.is_(False),
            )
            if app_id is not None:
                stmt = stmt.where(AppUser.app_id == app_id)
            row = await session.execute(stmt)
            return row.scalar_one_or_none()

    async def create(
        self,
        *,
        username: str,
        password_hash: str,
        tenant_id: str = "global",
        role: str = "member",
        app_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
    ) -> AppUser:
        now = datetime.now(UTC)
        user = AppUser(
            uid=_new_uid(),
            tenant_id=tenant_id,
            username=username,
            email=email,
            phone=phone,
            password_hash=password_hash,
            role=role,
            app_id=app_id,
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

    async def list_by_tenant(
        self, tenant_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[AppUser]:
        async with db_manager.read_session() as session:
            row = await session.execute(
                select(AppUser)
                .where(AppUser.tenant_id == tenant_id, AppUser.is_deleted.is_(False))
                .order_by(AppUser.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            return list(row.scalars().all())

    async def count_by_tenant(self, tenant_id: str) -> int:
        async with db_manager.read_session() as session:
            row = await session.execute(
                select(func.count(AppUser.id)).where(
                    AppUser.tenant_id == tenant_id, AppUser.is_deleted.is_(False)
                )
            )
            return row.scalar_one() or 0

    async def update_role(self, uid: str, role: str) -> AppUser | None:
        validate_role(role)
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.role = role
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user

    async def update_app_id(self, uid: str, app_id: str | None) -> AppUser | None:
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.app_id = app_id
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user

    async def set_active(self, uid: str, is_active: bool) -> AppUser | None:
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.is_active = is_active
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user

    async def soft_delete(self, uid: str) -> bool:
        async with db_manager.session() as session:
            result = await session.execute(
                update(AppUser)
                .where(AppUser.uid == uid, AppUser.is_deleted.is_(False))
                .values(is_deleted=True, is_active=False, updated_at=datetime.now(UTC))
            )
            await session.commit()
            return result.rowcount > 0

    async def update_password(self, uid: str, password_hash: str) -> AppUser | None:
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.password_hash = password_hash
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user

    async def update_mfa(
        self,
        uid: str,
        *,
        mfa_secret: str | None,
        mfa_enabled: bool,
        mfa_recovery_codes: str | None = None,
    ) -> AppUser | None:
        """7.8.1 更新 MFA 配置.

        - mfa_secret: 已加密的 TOTP 密钥
        - mfa_enabled: 激活态标记
        - mfa_recovery_codes: 已加密的恢复码 JSON (传 None 表示不修改该字段, 传空串/显式值则覆盖)
        """
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.mfa_secret = mfa_secret
            user.mfa_enabled = mfa_enabled
            if mfa_recovery_codes is not None:
                user.mfa_recovery_codes = mfa_recovery_codes or None
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user

    async def update_sso_identity(self, uid: str, identity: dict) -> AppUser | None:
        """7.8.1 写入/更新 SSO 身份映射 {provider, sub, email, name}."""
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.sso_identity = identity
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user

    async def update_passkey_credentials(self, uid: str, credentials: list) -> AppUser | None:
        """7.8.7 全量覆盖写入 Passkey 公钥凭证列表."""
        async with db_manager.session() as session:
            row = await session.execute(select(AppUser).where(AppUser.uid == uid))
            user = row.scalar_one_or_none()
            if user is None:
                return None
            user.passkey_credentials = credentials
            user.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(user)
            return user