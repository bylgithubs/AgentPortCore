from __future__ import annotations

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.domain.stable.services.verification_code_service import (
    get_verification_code_service,
)
from agentportcore.engine.infrastructure.authz.audit import record_login
from agentportcore.engine.infrastructure.postgres.user_repository import UserRepository
from agentportcore.engine.server.deps.auth import get_current_user
from agentportcore.engine.server.schemas.auth_schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RefreshTokenRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SendCodeRequest,
    SendCodeResponse,
    UserResponse,
)
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError

router = APIRouter(prefix="/auth", tags=["auth"])


def _resolve_tenant_id(tenant_id: str | None) -> str:
    settings = get_settings()
    if settings.tenant_mode == "single":
        return "global"
    if not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="多租户模式下 tenant_id 必填",
        )
    return tenant_id


def _is_phone(value: str) -> bool:
    import re

    return bool(re.match(r"^1[3-9]\d{9}$", value or ""))


@router.post("/send-code", response_model=SendCodeResponse)
async def send_code(req: SendCodeRequest) -> SendCodeResponse:
    settings = get_settings()
    svc = get_verification_code_service()
    try:
        await svc.send_code(req.target, req.purpose)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None
    return SendCodeResponse(
        sent=True,
        expires_in=settings.verification_code_expire_seconds,
        resend_after=settings.verification_code_resend_interval,
    )


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(req: RegisterRequest) -> AuthResponse:
    settings = get_settings()
    if not settings.allow_public_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="当前未开放公开注册",
        )

    tenant_id = _resolve_tenant_id(req.tenant_id)

    svc = get_verification_code_service()
    if not svc.verify_code(req.target, "register", req.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="验证码错误或已过期",
        )

    repo = UserRepository()
    auth_service = get_auth_service()

    existing_user = await repo.get_by_username(req.username, tenant_id, app_id=req.client)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="用户名已被注册",
        )

    if _is_phone(req.target):
        existing = await repo.get_by_phone(req.target, tenant_id, app_id=req.client)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该手机号已被注册",
            )
    else:
        existing = await repo.get_by_email(req.target, tenant_id, app_id=req.client)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该邮箱已被注册",
            )

    password_hash = auth_service.hash_password(req.password)
    role = "super_admin" if req.client == "console" else "member"
    try:
        user = await repo.create(
            username=req.username,
            password_hash=password_hash,
            tenant_id=tenant_id,
            role=role,
            app_id=req.client,
            email=None if _is_phone(req.target) else req.target,
            phone=req.target if _is_phone(req.target) else None,
        )
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="用户已存在",
        ) from None

    from agentportcore.engine.infrastructure.authz.user_sync import (
        sync_user_tenant_membership,
    )

    await sync_user_tenant_membership(user.uid, user.tenant_id, user.role)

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
async def login(req: LoginRequest, request: Request) -> AuthResponse:
    tenant_id = _resolve_tenant_id(req.tenant_id)
    client_ip = request.client.host if request.client else None

    repo = UserRepository()
    auth_service = get_auth_service()

    try:
        user = await repo.find_by_identifier(req.identifier, tenant_id, app_id=req.client)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="账号不存在或密码错误",
            )

        if req.code is not None:
            target = user.phone or user.email
            if not target:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="该账号未绑定手机号或邮箱，无法使用验证码登录",
                )
            svc = get_verification_code_service()
            if not svc.verify_code(target, "login", req.code):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="验证码错误或已过期",
                )
        else:
            if not auth_service.verify_password(req.password, user.password_hash):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="账号不存在或密码错误",
                )

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="账号已被禁用",
            )

        if req.client == "console" and user.role != "super_admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="该账号无权登录控制台",
            )
        if req.client.startswith("product-") and user.role != "member":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="该账号无权登录产品端",
            )

        await repo.update_last_login(user.id)

        access_token = auth_service.create_access_token(
            uid=user.uid, tenant_id=user.tenant_id, role=user.role
        )
        refresh_token = auth_service.create_refresh_token(
            uid=user.uid, tenant_id=user.tenant_id
        )
        record_login(
            identifier=req.identifier, tenant_id=tenant_id, success=True,
            uid=user.uid, client_ip=client_ip,
        )
        return AuthResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=auth_service.access_expire_seconds,
            user=UserResponse.model_validate(user),
        )
    except HTTPException as exc:
        record_login(
            identifier=req.identifier, tenant_id=tenant_id, success=False,
            reason=str(exc.detail), client_ip=client_ip,
        )
        raise


@router.post("/reset-password")
async def reset_password(req: ResetPasswordRequest):
    tenant_id = _resolve_tenant_id(req.tenant_id)

    repo = UserRepository()
    if _is_phone(req.target):
        user = await repo.get_by_phone(req.target, tenant_id, app_id=req.client)
    else:
        user = await repo.get_by_email(req.target, tenant_id, app_id=req.client)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="该手机号或邮箱未注册",
        )

    svc = get_verification_code_service()
    if not svc.verify_code(req.target, "reset_password", req.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="验证码错误或已过期",
        )

    auth_service = get_auth_service()
    password_hash = auth_service.hash_password(req.new_password)
    await repo.update_password(user.uid, password_hash)
    return {"reset": True, "uid": user.uid}


@router.post("/refresh", response_model=AuthResponse)
async def refresh_token(req: RefreshTokenRequest) -> AuthResponse:
    auth_service = get_auth_service()
    payload = auth_service.decode_token(req.refresh_token)
    if payload is None or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="刷新令牌无效或已过期",
        )

    from agentportcore.engine.infrastructure.authz.token_revocation import is_token_revoked

    if await is_token_revoked(payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="令牌已被吊销，请重新登录",
        )

    uid = payload.get("sub")
    tenant_id = payload.get("tenant_id")
    if not uid or not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="刷新令牌无效",
        )

    repo = UserRepository()
    user = await repo.get_by_uid(uid)
    if user is None or not user.is_active or user.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户不存在或已被禁用",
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