from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.domain.value_objects.roles import is_at_least
from agentportcore.engine.infrastructure.postgres.models import AppUser
from agentportcore.engine.infrastructure.postgres.permission_adapter import (
    get_permission_adapter,
)
from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository

if TYPE_CHECKING:
    from agentportcore.engine.domain.stable.services.auth_service import AuthService

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AppUser:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    auth_service = get_auth_service()
    payload = auth_service.decode_token(token)
    if payload is None or payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    uid = payload.get("sub")
    if not uid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is None or not user.is_active or user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or deactivated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AppUser | None:
    if credentials is None or not credentials.credentials:
        return None
    token = credentials.credentials
    auth_service = get_auth_service()
    payload = auth_service.decode_token(token)
    if payload is None or payload.get("type") != "access":
        return None
    uid = payload.get("sub")
    if not uid:
        return None
    repo = UserRepository()
    return await repo.get_by_uid(uid)


def require_role(*allowed_roles: str) -> Callable:
    """基于 users.role 全局身份的角色校验依赖.

    用法:
        @router.get("/admin/stats")
        async def admin_stats(user: AppUser = Depends(require_role("super_admin", "ops"))):
            ...
    """

    async def _check(current_user: AppUser = Depends(get_current_user)) -> AppUser:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"role '{current_user.role}' is not allowed, required one of: {list(allowed_roles)}",
            )
        return current_user

    return _check


def require_min_role(min_role: str) -> Callable:
    """要求用户角色层级 >= min_role.

    用法:
        @router.get("/admin/stats")
        async def admin_stats(user: AppUser = Depends(require_min_role("ops"))):
            ...
    """

    async def _check(current_user: AppUser = Depends(get_current_user)) -> AppUser:
        if not is_at_least(current_user.role, min_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"role '{current_user.role}' is below required '{min_role}'",
            )
        return current_user

    return _check


def require_system_action(action: str) -> Callable:
    """控制台系统级动作权限校验.

    基于 resource_permissions + users.role 统一判定.
    action 取值见 SYSTEM_ACTION_ROLES.
    """

    async def _check(current_user: AppUser = Depends(get_current_user)) -> AppUser:
        adapter = get_permission_adapter()
        allowed = await adapter.check_system_action(current_user.uid, action)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"user does not have permission to {action}",
            )
        return current_user

    return _check