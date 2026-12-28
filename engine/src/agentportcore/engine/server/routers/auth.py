from __future__ import annotations

import time
from datetime import datetime, timezone
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.domain.stable.services.verification_code_service import (
    get_verification_code_service,
)
from agentportcore.engine.domain.stable.services.mfa_service import get_mfa_service
from agentportcore.engine.domain.stable.services.sso_service import SsoError, get_sso_service
from agentportcore.engine.domain.stable.services.passkey_service import PasskeyError, get_passkey_service
from agentportcore.engine.infrastructure.authz.audit import record_login, record_mfa_change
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
    MfaActivateRequest,
    MfaActivateResponse,
    MfaChallengeResponse,
    MfaEnrollRequest,
    MfaEnrollResponse,
    MfaRecoveryCodesRequest,
    MfaRecoveryCodesResponse,
    MfaStatusResponse,
    MfaVerifyRequest,
    PasskeyCredentialsResponse,
    PasskeyLoginBeginRequest,
    PasskeyLoginFinishRequest,
    PasskeyOptionsResponse,
    PasskeyRegisterFinishRequest,
)
from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.responses import RedirectResponse
from sqlalchemy.exc import IntegrityError

router = APIRouter(prefix="/auth", tags=["auth"])

_logout_bearer = HTTPBearer(auto_error=False)


def _verify_mfa_second_factor(user, code: str, mfa_svc) -> tuple[bool, bool, str | None]:
    """校验 MFA 第二因子: 先 TOTP (带防重放), 失败再尝试一次性恢复码.

    返回 (是否通过, 是否用了恢复码, 恢复码命中后的新加密串; 未命中为 None).
    """
    secret = mfa_svc.decrypt_secret(user.mfa_secret)
    if mfa_svc.verify_totp_once(uid=user.uid, secret=secret, code=code):
        return True, False, None
    matched, _remaining, new_enc = mfa_svc.consume_recovery_code(user.mfa_recovery_codes, code)
    if matched:
        return True, True, new_enc
    return False, False, None


async def _blacklist_token_string(auth_service, token: str, *, expected_type: str | None = None) -> None:
    payload = auth_service.decode_token(token)
    if not payload:
        return
    if expected_type and payload.get("type") != expected_type:
        return
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not jti or not isinstance(exp, (int, float)):
        return
    from agentportcore.engine.infrastructure.authz.token_revocation import blacklist_jti

    ttl = max(1, int(exp - time.time()))
    await blacklist_jti(jti, ttl_seconds=ttl)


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


@router.post("/login", response_model=MfaChallengeResponse | AuthResponse)
async def login(req: LoginRequest, request: Request) -> MfaChallengeResponse | AuthResponse:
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

        # 7.8.1 MFA: 已激活用户需二次校验; 一步完成 (带 mfa_code) 直接校验, 否则签发挑战令牌走两步
        if user.mfa_enabled:
            mfa_svc = get_mfa_service()
            if req.mfa_code is not None:
                ok, is_recovery, new_enc = _verify_mfa_second_factor(user, req.mfa_code, mfa_svc)
                if not ok:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="MFA 验证码或恢复码错误或已过期",
                    )
                if is_recovery:
                    await repo.update_mfa(
                        user.uid, mfa_secret=user.mfa_secret, mfa_enabled=True,
                        mfa_recovery_codes=new_enc or "",
                    )
                    record_mfa_change(uid=user.uid, tenant_id=user.tenant_id, action="recovery_used", detail="login", client_ip=client_ip)
            else:
                challenge = mfa_svc.create_challenge_token(
                    uid=user.uid, tenant_id=user.tenant_id
                )
                return MfaChallengeResponse(mfa_challenge=challenge, expires_in=300)

        await repo.update_last_login(user.id)

        mfa_verified = bool(user.mfa_enabled)
        access_token = auth_service.create_access_token(
            uid=user.uid, tenant_id=user.tenant_id, role=user.role,
            mfa_verified=mfa_verified,
        )
        refresh_token = auth_service.create_refresh_token(
            uid=user.uid, tenant_id=user.tenant_id, mfa_verified=mfa_verified,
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
        uid=user.uid, tenant_id=user.tenant_id, role=user.role,
        mfa_verified=bool(payload.get("mfa_verified", False)),
    )
    return AuthResponse(
        access_token=access_token,
        refresh_token=req.refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )


@router.post("/logout")
async def logout(
    current_user=Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials | None = Depends(_logout_bearer),
    refresh_token: str = Body(default=""),
    all_devices: bool = Body(default=False),
) -> dict[str, bool]:
    """7.8.9 登出: 吊销当前 access token (jti 黑名单); 可选吊销 refresh / 全部设备.

    - 当前 access token 的 jti 写入 Redis 黑名单 (TTL = 剩余有效期, 到期自清理).
    - 传入 refresh_token 时一并吊销其 jti.
    - all_devices=True 时写入 revoked_before 时间戳, 使该用户全部已签发 token 失效.
    """
    auth_service = get_auth_service()
    if credentials is not None and credentials.credentials:
        await _blacklist_token_string(
            auth_service, credentials.credentials, expected_type="access"
        )
    if refresh_token:
        await _blacklist_token_string(
            auth_service, refresh_token, expected_type="refresh"
        )
    if all_devices:
        from agentportcore.engine.infrastructure.authz.token_revocation import revoke_user_tokens

        await revoke_user_tokens(current_user.uid)
    return {"revoked": True}


@router.get("/me", response_model=MeResponse)
async def get_me(current_user=Depends(get_current_user)) -> MeResponse:
    return MeResponse.model_validate(current_user)


@router.get("/mfa/status", response_model=MfaStatusResponse)
async def mfa_status(current_user=Depends(get_current_user)) -> MfaStatusResponse:
    """7.8.1 查询当前用户 MFA 激活状态与剩余恢复码数量."""
    mfa_svc = get_mfa_service()
    remaining = len(mfa_svc.decrypt_recovery_codes(current_user.mfa_recovery_codes))
    return MfaStatusResponse(
        mfa_enabled=bool(current_user.mfa_enabled),
        recovery_codes_remaining=remaining,
    )


@router.post("/mfa/enroll", response_model=MfaEnrollResponse)
async def mfa_enroll(req: MfaEnrollRequest, request: Request, current_user=Depends(get_current_user)) -> MfaEnrollResponse:
    """7.8.1 开始绑定 TOTP: step-up 重输密码后生成共享密钥 (明文仅返回一次), 加密写入 mfa_secret 但不激活.

    重输密码防止会话被劫持后攻击者反绑 MFA 锁定原用户.
    """
    client_ip = request.client.host if request.client else None
    auth_service = get_auth_service()
    if not auth_service.verify_password(req.password, current_user.password_hash):
        record_mfa_change(uid=current_user.uid, tenant_id=current_user.tenant_id, action="enroll", success=False, detail="password_mismatch", client_ip=client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="密码错误, 无法开始绑定 MFA",
        )
    if current_user.mfa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MFA 已激活, 如需重新绑定请先关闭",
        )
    mfa_svc = get_mfa_service()
    secret = mfa_svc.generate_secret()
    repo = UserRepository()
    await repo.update_mfa(current_user.uid, mfa_secret=mfa_svc.encrypt_secret(secret), mfa_enabled=False)
    return MfaEnrollResponse(
        secret=secret,
        otpauth_uri=mfa_svc.build_provisioning_uri(account_name=current_user.username, secret=secret),
    )


@router.post("/mfa/activate", response_model=MfaActivateResponse)
async def mfa_activate(req: MfaActivateRequest, request: Request, current_user=Depends(get_current_user)) -> MfaActivateResponse:
    """7.8.1 确认绑定: 校验当前 TOTP 验证码通过后激活 MFA, 并生成一次性恢复码 (仅本次返回明文)."""
    client_ip = request.client.host if request.client else None
    repo = UserRepository()
    mfa_svc = get_mfa_service()
    secret = mfa_svc.decrypt_secret(current_user.mfa_secret)
    if not mfa_svc.verify_totp_once(uid=current_user.uid, secret=secret, code=req.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MFA 验证码错误或已过期, 无法激活",
        )
    recovery_codes = mfa_svc.generate_recovery_codes()
    await repo.update_mfa(
        current_user.uid, mfa_secret=current_user.mfa_secret, mfa_enabled=True,
        mfa_recovery_codes=mfa_svc.encrypt_recovery_codes(recovery_codes),
    )
    record_mfa_change(uid=current_user.uid, tenant_id=current_user.tenant_id, action="enable", client_ip=client_ip)
    return MfaActivateResponse(mfa_enabled=True, recovery_codes=recovery_codes)


@router.post("/mfa/verify", response_model=AuthResponse)
async def mfa_verify(req: MfaVerifyRequest, request: Request) -> AuthResponse:
    """7.8.1 登录第二步: 凭挑战令牌 + TOTP 验证码 (或恢复码) 换取正式访问令牌."""
    client_ip = request.client.host if request.client else None
    mfa_svc = get_mfa_service()
    payload = mfa_svc.verify_challenge_token(req.mfa_challenge)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA 挑战令牌无效或已过期",
        )
    uid = payload.get("sub")
    tenant_id = payload.get("tenant_id")
    repo = UserRepository()
    user = await repo.get_by_uid(uid) if uid else None
    if user is None or not user.is_active or user.is_deleted or user.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户不存在或已被禁用",
        )
    ok, is_recovery, new_enc = _verify_mfa_second_factor(user, req.code, mfa_svc)
    if not ok:
        record_login(identifier=user.username, tenant_id=user.tenant_id, success=False, reason="mfa_invalid", client_ip=client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA 验证码或恢复码错误或已过期",
        )
    if is_recovery:
        await repo.update_mfa(
            user.uid, mfa_secret=user.mfa_secret, mfa_enabled=True,
            mfa_recovery_codes=new_enc or "",
        )
        record_mfa_change(uid=user.uid, tenant_id=user.tenant_id, action="recovery_used", detail="mfa_verify", client_ip=client_ip)
    await repo.update_last_login(user.id)
    auth_service = get_auth_service()
    access_token = auth_service.create_access_token(uid=user.uid, tenant_id=user.tenant_id, role=user.role, mfa_verified=True)
    refresh_token = auth_service.create_refresh_token(uid=user.uid, tenant_id=user.tenant_id, mfa_verified=True)
    record_login(identifier=user.username, tenant_id=user.tenant_id, success=True, uid=user.uid, client_ip=client_ip)
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )


@router.post("/mfa/recovery-codes", response_model=MfaRecoveryCodesResponse)
async def mfa_recovery_codes(req: MfaRecoveryCodesRequest, request: Request, current_user=Depends(get_current_user)) -> MfaRecoveryCodesResponse:
    """7.8.1 查看恢复码: step-up 重输密码后返回剩余恢复码明文 (仅本次返回)."""
    client_ip = request.client.host if request.client else None
    if not current_user.mfa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="MFA 未启用")
    auth_service = get_auth_service()
    if not auth_service.verify_password(req.password, current_user.password_hash):
        record_mfa_change(uid=current_user.uid, tenant_id=current_user.tenant_id, action="recovery_view", success=False, detail="password_mismatch", client_ip=client_ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="密码错误")
    mfa_svc = get_mfa_service()
    codes = mfa_svc.decrypt_recovery_codes(current_user.mfa_recovery_codes)
    record_mfa_change(uid=current_user.uid, tenant_id=current_user.tenant_id, action="recovery_view", client_ip=client_ip)
    return MfaRecoveryCodesResponse(recovery_codes=codes, remaining=len(codes))


@router.post("/mfa/disable", response_model=MfaStatusResponse)
async def mfa_disable(req: MfaActivateRequest, request: Request, current_user=Depends(get_current_user)) -> MfaStatusResponse:
    """7.8.1 关闭 MFA: 需校验当前 TOTP 验证码 (防重放), 通过后清除密钥/恢复码并停用."""
    client_ip = request.client.host if request.client else None
    if not current_user.mfa_enabled:
        return MfaStatusResponse(mfa_enabled=False, recovery_codes_remaining=0)
    mfa_svc = get_mfa_service()
    secret = mfa_svc.decrypt_secret(current_user.mfa_secret)
    if not mfa_svc.verify_totp_once(uid=current_user.uid, secret=secret, code=req.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MFA 验证码错误, 无法关闭",
        )
    repo = UserRepository()
    await repo.update_mfa(current_user.uid, mfa_secret=None, mfa_enabled=False, mfa_recovery_codes="")
    record_mfa_change(uid=current_user.uid, tenant_id=current_user.tenant_id, action="disable", client_ip=client_ip)
    return MfaStatusResponse(mfa_enabled=False, recovery_codes_remaining=0)


def _sso_callback_url(request: Request, provider: str) -> str:
    settings = get_settings()
    base = (settings.sso_callback_base_url or str(request.base_url)).rstrip("/")
    return f"{base}/auth/sso/{provider}/callback"


@router.get("/sso/{provider}")
async def sso_login(provider: str, request: Request):
    """7.8.1 发起 OIDC/OAuth2 授权码流, 302 重定向到 IdP."""
    settings = get_settings()
    if not settings.sso_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO 未启用")
    sso = get_sso_service()
    if sso.get_provider(provider) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未知 SSO provider: {provider}")
    callback = _sso_callback_url(request, provider)
    try:
        url = await sso.build_authorize_url(provider, callback)
    except SsoError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return RedirectResponse(url)


@router.get("/sso/{provider}/callback", response_model=AuthResponse)
async def sso_callback(
    provider: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> AuthResponse:
    """7.8.1 SSO 回调: 校验 state → 换 token → upsert 用户 → 签发 JWT."""
    if error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"SSO 登录被拒绝: {error}")
    if not code or not state:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="SSO 回调缺少 code 或 state")
    settings = get_settings()
    if not settings.sso_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO 未启用")
    sso = get_sso_service()
    cfg = sso.get_provider(provider)
    if cfg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未知 SSO provider: {provider}")
    if not sso.verify_state_token(state, provider):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="SSO state 无效或已过期")
    callback = _sso_callback_url(request, provider)
    try:
        identity = await sso.exchange(provider, callback, code)
    except SsoError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    email = identity.get("email")
    sub = identity["sub"]
    repo = UserRepository()
    user = await repo.get_by_email(email, cfg.tenant_id) if email else None
    if user is None:
        username = (identity.get("name") or email or f"sso_{sub[:12]}")[:128]
        try:
            user = await repo.create(
                username=username, password_hash=None,
                tenant_id=cfg.tenant_id, role=cfg.default_role, email=email,
            )
        except IntegrityError:
            user = await repo.create(
                username=f"sso_{sub[:12]}", password_hash=None,
                tenant_id=cfg.tenant_id, role=cfg.default_role, email=email,
            )
    await repo.update_sso_identity(
        user.uid, {"provider": provider, "sub": sub, "email": email, "name": identity.get("name")}
    )
    from agentportcore.engine.infrastructure.authz.user_sync import (
        sync_user_group_membership,
        sync_user_tenant_membership,
    )

    await sync_user_tenant_membership(user.uid, user.tenant_id, user.role)
    await sync_user_group_membership(user.uid, user.tenant_id, identity.get("groups"))
    auth_service = get_auth_service()
    access_token = auth_service.create_access_token(uid=user.uid, tenant_id=user.tenant_id, role=user.role)
    refresh_token = auth_service.create_refresh_token(uid=user.uid, tenant_id=user.tenant_id)
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )


def _passkey_web_context(request: Request) -> tuple[str, str]:
    svc = get_passkey_service()
    rp_id = svc.resolve_rp_id(request.url.hostname)
    origin = svc.check_origin(request.headers.get("origin"))
    return rp_id, origin


@router.post("/passkey/register/begin", response_model=PasskeyOptionsResponse)
async def passkey_register_begin(
    request: Request, current_user=Depends(get_current_user)
) -> PasskeyOptionsResponse:
    """7.8.7 已登录用户发起 Passkey 注册 (WebAuthn attestation)."""
    svc = get_passkey_service()
    rp_id, _ = _passkey_web_context(request)
    return PasskeyOptionsResponse(
        **svc.begin_registration(current_user.uid, current_user.username, rp_id)
    )


@router.post("/passkey/register/finish", response_model=PasskeyCredentialsResponse)
async def passkey_register_finish(
    req: PasskeyRegisterFinishRequest,
    request: Request,
    current_user=Depends(get_current_user),
) -> PasskeyCredentialsResponse:
    svc = get_passkey_service()
    rp_id, origin = _passkey_web_context(request)
    try:
        cred = svc.finish_registration(
            current_user.uid, req.credential, req.challenge_token, rp_id, origin
        )
    except PasskeyError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    creds = list(current_user.passkey_credentials or [])
    creds.append({**cred, "created_at": datetime.now(timezone.utc).isoformat()})
    repo = UserRepository()
    await repo.update_passkey_credentials(current_user.uid, creds)
    return PasskeyCredentialsResponse(credentials=creds)


@router.get("/passkey/credentials", response_model=PasskeyCredentialsResponse)
async def passkey_list_credentials(
    current_user=Depends(get_current_user),
) -> PasskeyCredentialsResponse:
    return PasskeyCredentialsResponse(credentials=list(current_user.passkey_credentials or []))


@router.post("/passkey/login/begin", response_model=PasskeyOptionsResponse)
async def passkey_login_begin(
    req: PasskeyLoginBeginRequest, request: Request
) -> PasskeyOptionsResponse:
    """7.8.7 Passkey 登录: 按用户名查凭证并生成 assertion options."""
    repo = UserRepository()
    user = await repo.get_by_username(req.username)
    if user is None or not user.passkey_credentials:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="无可用 Passkey 凭证")
    svc = get_passkey_service()
    rp_id, _ = _passkey_web_context(request)
    return PasskeyOptionsResponse(
        **svc.begin_authentication(user.uid, user.passkey_credentials, rp_id)
    )


@router.post("/passkey/login/finish", response_model=AuthResponse)
async def passkey_login_finish(
    req: PasskeyLoginFinishRequest, request: Request
) -> AuthResponse:
    repo = UserRepository()
    user = await repo.get_by_username(req.username)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Passkey 登录失败")
    svc = get_passkey_service()
    rp_id, origin = _passkey_web_context(request)
    try:
        result = svc.finish_authentication(
            user.uid,
            user.passkey_credentials or [],
            req.credential,
            req.challenge_token,
            rp_id,
            origin,
        )
    except PasskeyError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    creds = []
    for c in user.passkey_credentials or []:
        if c.get("credential_id") == result["credential_id"]:
            c = {**c, "sign_count": result["new_sign_count"]}
        creds.append(c)
    await repo.update_passkey_credentials(user.uid, creds)
    from agentportcore.engine.infrastructure.authz.user_sync import sync_user_tenant_membership

    await sync_user_tenant_membership(user.uid, user.tenant_id, user.role)
    auth_service = get_auth_service()
    access_token = auth_service.create_access_token(uid=user.uid, tenant_id=user.tenant_id, role=user.role, mfa_verified=True)
    refresh_token = auth_service.create_refresh_token(uid=user.uid, tenant_id=user.tenant_id, mfa_verified=True)
    return AuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=auth_service.access_expire_seconds,
        user=UserResponse.model_validate(user),
    )