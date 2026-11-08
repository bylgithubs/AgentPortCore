from __future__ import annotations

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository
from agentportcore.engine.server.deps.auth import get_current_user
from agentportcore.engine.server.schemas.auth_schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RefreshTokenRequest,
    RegisterRequest,
    UserResponse,
)
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError

router = APIRouter(prefix="/auth", tags=["auth"])


def _resolve_tenant_id(tenant_id: str | None) -> str:
    settings = get_settings()
    if settings.tenant_mode == "single":
        return "global"
    if not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tenant_id is required in multi-tenant mode",
        )
    return tenant_id


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(req: RegisterRequest) -> AuthResponse:
    settings = get_settings()
    if not settings.allow_public_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public registration is disabled",
        )

    tenant_id = _resolve_tenant_id(req.tenant_id)

    repo = UserRepository()
    auth_service = get_auth_service()

    existing = await repo.get_by_email(req.email, tenant_id)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    existing_user = await repo.get_by_username(req.username, tenant_id)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username already taken",
        )

    password_hash = auth_service.hash_password(req.password)
    try:
        user = await repo.create(
            username=req.username,
            email=req.email,
            password_hash=password_hash,
            tenant_id=tenant_id,
            role="member",
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User already exists",
        ) from None

    access_token = auth_service.create_access_token(
        uid=user.uid, tenant_id=user.tenant_id, role=user.role
    )
    refresh_token = auth_service.create_refresh_token(
        uid=user.uid, tenant_id=user.tenant_id
    )
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )


@router.post("/login", response_model=AuthResponse)
async def login(req: LoginRequest) -> AuthResponse:
    tenant_id = _resolve_tenant_id(req.tenant_id)

    repo = UserRepository()
    auth_service = get_auth_service()

    user = await repo.get_by_email(req.email, tenant_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not auth_service.verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated",
        )

    await repo.update_last_login(user.id)

    access_token = auth_service.create_access_token(
        uid=user.uid, tenant_id=user.tenant_id, role=user.role
    )
    refresh_token = auth_service.create_refresh_token(
        uid=user.uid, tenant_id=user.tenant_id
    )
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )


@router.post("/refresh", response_model=AuthResponse)
async def refresh_token(req: RefreshTokenRequest) -> AuthResponse:
    auth_service = get_auth_service()
    payload = auth_service.decode_token(req.refresh_token)
    if payload is None or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    uid = payload.get("sub")
    tenant_id = payload.get("tenant_id")
    if not uid or not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token payload",
        )

    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is None or not user.is_active or user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or deactivated",
        )

    access_token = auth_service.create_access_token(
        uid=user.uid, tenant_id=user.tenant_id, role=user.role
    )
    return AuthResponse(
        access_token=access_token,
        refresh_token=req.refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )


@router.get("/me", response_model=MeResponse)
async def get_me(current_user=Depends(get_current_user)) -> MeResponse:
    return MeResponse.model_validate(current_user)