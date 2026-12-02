from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.domain.value_objects.roles import is_at_least
from agentportcore.engine.infrastructure.authz.delegation import set_mfa_verified
from agentportcore.engine.infrastructure.postgres.models import AppUser
from agentportcore.engine.infrastructure.postgres.permission_adapter import (
    get_permission_adapter,
)
from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository
from agentportcore.engine.server.middleware import current_user as _current_user_ctx
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

if TYPE_CHECKING:
    from agentportcore.engine.domain.stable.services.auth_service import AuthService

_bearer_scheme = HTTPBearer(auto_error=False)

# 流式端点 (SSE) 浏览器 EventSource 无法设置 Authorization header,
# 仅这类端点允许通过 query 传递 access_token / token 作为兜底鉴权.
_SSE_PATH_MARKERS = ("/events", "/stream")


def _resolve_bearer_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str | None:
    if credentials is not None and credentials.credentials:
        return credentials.credentials
    path = request.url.path
    if any(marker in path for marker in _SSE_PATH_MARKERS):
        return request.query_params.get("access_token") or request.query_params.get("token")
    return None


async def _resolve_dev_user(token: str) -> AppUser | None:
    """7.8.6 开发态固定 token 直接鉴权: 命中后映射到 global 租户的 super_admin 调试账号.

    仅 dev/local/test 生效; prod 下 dev_fixed_token 已被启动期校验拒绝, 此处双重兜底.
    """
    settings = get_settings()
    if settings.app_env == "prod" or not settings.dev_fixed_token:
        return None
    if token != settings.dev_fixed_token:
        return None
    repo = UserRepository()
    try:
        users = await repo.list_by_tenant("global", limit=50)
    except Exception:
        return None
    for u in users:
        if u.role == "super_admin" and u.is_active and not u.is_deleted:
            return u
    return None


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AppUser:
    token = _resolve_bearer_token(request, credentials)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少认证凭证",
            headers={"WWW-Authenticate": "Bearer"},
        )

    dev_user = await _resolve_dev_user(token)
    if dev_user is not None:
        _current_user_ctx.set(dev_user)
        return dev_user
    auth_service = get_auth_service()
    payload = auth_service.decode_token(token)
    if payload is None or payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="令牌无效或已过期",
            headers={"WWW-Authenticate": "Bearer"},
        )
    set_mfa_verified(bool(payload.get("mfa_verified", False)))

    from agentportcore.engine.infrastructure.authz.token_revocation import is_token_revoked

    if await is_token_revoked(payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="令牌已被吊销，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )

    uid = payload.get("sub")
    if not uid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="令牌内容无效",
            headers={"WWW-Authenticate": "Bearer"},
        )

    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is None or not user.is_active or user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户不存在或已被禁用",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _current_user_ctx.set(user)
    return user


async def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AppUser | None:
    token = _resolve_bearer_token(request, credentials)
    if not token:
        return None
    dev_user = await _resolve_dev_user(token)
    if dev_user is not None:
        _current_user_ctx.set(dev_user)
        return dev_user
    auth_service = get_auth_service()
    payload = auth_service.decode_token(token)
    if payload is None or payload.get("type") != "access":
        return None
    set_mfa_verified(bool(payload.get("mfa_verified", False)))
    from agentportcore.engine.infrastructure.authz.token_revocation import is_token_revoked

    if await is_token_revoked(payload):
        return None
    uid = payload.get("sub")
    if not uid:
        return None
    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is not None:
        _current_user_ctx.set(user)
    return user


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
                detail=f"角色 '{current_user.role}' 无权限，需要角色之一：{list(allowed_roles)}",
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
                detail=f"角色 '{current_user.role}' 权限不足，需要 '{min_role}' 及以上",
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
                detail=f"无权限执行操作：{action}",
            )
        return current_user

    return _check
