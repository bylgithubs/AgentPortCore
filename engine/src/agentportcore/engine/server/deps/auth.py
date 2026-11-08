from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.infrastructure.postgres.models import AppUser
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