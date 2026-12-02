"""初始化默认用户账号.

- 控制台管理员: admin123 / admin123 (super_admin, app_id=console)
- 产品A用户:  user123  / user123  (member, app_id=product-a)
"""
from __future__ import annotations

from loguru import logger


async def init_default_users() -> None:
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if settings.app_env == "prod":
        logger.info("[init-users] prod 环境跳过预置账号创建 (7.20.3)")
        return
    if not getattr(settings, "dev_preset_accounts", True):
        logger.info("[init-users] dev_preset_accounts=false, 跳过预置账号创建 (7.20.3)")
        return

    from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
    from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository

    repo = UserRepository()
    auth_service = get_auth_service()

    defaults = [
        {
            "username": "admin123",
            "password": "admin123",
            "role": "super_admin",
            "app_id": "console",
            "email": "admin@agentport.local",
        },
        {
            "username": "user123",
            "password": "user123",
            "role": "member",
            "app_id": "product-a",
            "email": "user@agentport.local",
        },
    ]

    for item in defaults:
        existing = await repo.get_by_username(item["username"], "global")
        if existing:
            if existing.app_id is None:
                await repo.update_app_id(existing.uid, item["app_id"])
                logger.info(
                    f"[init-users] backfill app_id={item['app_id']} for existing user: {item['username']}"
                )
            else:
                logger.debug(f"[init-users] user already exists: {item['username']}")
            continue
        password_hash = auth_service.hash_password(item["password"])
        created = await repo.create(
            username=item["username"],
            password_hash=password_hash,
            tenant_id="global",
            role=item["role"],
            app_id=item["app_id"],
            email=item["email"],
        )
        from agentportcore.engine.infrastructure.authz.user_sync import (
            sync_user_tenant_membership,
        )

        await sync_user_tenant_membership(created.uid, created.tenant_id, created.role)
        logger.info(
            f"[init-users] created default user: {item['username']} "
            f"(role={item['role']}, app_id={item['app_id']}, password={item['password']})"
        )
