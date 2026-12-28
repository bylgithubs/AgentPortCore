from __future__ import annotations

import re
from datetime import datetime

from agentportcore.engine.config.settings import get_settings
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

PHONE_PATTERN = re.compile(r"^1[3-9]\d{9}$")
CLIENT_PATTERN = re.compile(r"^(console|product-[a-z0-9][a-z0-9-]*)$")


def _is_phone(value: str) -> bool:
    return bool(PHONE_PATTERN.match(value or ""))


class SendCodeRequest(BaseModel):
    target: str = Field(..., description="手机号或邮箱")
    purpose: str = Field(..., description="用途: register / login / reset_password")
    tenant_id: str | None = Field(default=None)
    client: str = Field(
        default="console",
        description="客户端类型: console=控制台, product-a/product-b/...=各产品端",
    )

    @field_validator("purpose")
    @classmethod
    def _validate_purpose(cls, v: str) -> str:
        if v not in {"register", "login", "reset_password"}:
            raise ValueError("用途必须是 register、login 或 reset_password 之一")
        return v

    @field_validator("client")
    @classmethod
    def _validate_client(cls, v: str) -> str:
        if not CLIENT_PATTERN.match(v or ""):
            raise ValueError('client 必须是 "console" 或 "product-<name>" 格式（如 product-a、product-b）')
        return v

    @field_validator("target")
    @classmethod
    def _validate_target(cls, v: str) -> str:
        if not _is_phone(v):
            try:
                EmailStr._validate(v)
            except Exception:
                raise ValueError("请输入有效的手机号或邮箱")
        return v


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=128, description="用户名")
    target: str = Field(..., description="手机号或邮箱 (注册凭证)")
    code: str = Field(..., min_length=4, max_length=8, description="验证码")
    password: str = Field(..., min_length=8, max_length=256, description="密码")
    tenant_id: str | None = Field(
        default=None,
        description="租户ID；多租户模式下必填，单租户模式下使用默认 global",
    )
    client: str = Field(
        default="console",
        description="客户端类型: console=控制台, product-a/product-b/...=各产品端",
    )

    @field_validator("client")
    @classmethod
    def _validate_client(cls, v: str) -> str:
        if not CLIENT_PATTERN.match(v or ""):
            raise ValueError('client 必须是 "console" 或 "product-<name>" 格式（如 product-a、product-b）')
        return v

    @field_validator("password")
    @classmethod
    def _validate_password(cls, v: str) -> str:
        settings = get_settings()
        if len(v) < settings.password_min_length:
            raise ValueError(f"密码长度不能少于 {settings.password_min_length} 位")
        return v

    @model_validator(mode="after")
    def _validate_target(self):
        if not _is_phone(self.target):
            try:
                EmailStr._validate(self.target)
            except Exception:
                raise ValueError("请输入有效的手机号或邮箱")
        return self


class LoginRequest(BaseModel):
    identifier: str = Field(..., description="用户名/手机号/邮箱")
    password: str | None = Field(default=None, description="密码 (密码登录时必填)")
    code: str | None = Field(default=None, min_length=4, max_length=8, description="验证码 (验证码登录时必填)")
    tenant_id: str | None = Field(
        default=None,
        description="租户ID；多租户模式下必填，单租户模式下使用默认 global",
    )
    mfa_code: str | None = Field(default=None, min_length=4, max_length=32, description="MFA TOTP 验证码或恢复码 (登录第二步或一步完成时提交)")
    mfa_challenge: str | None = Field(default=None, description="MFA 挑战令牌 (登录第二步提交, 由 /auth/login 第一步返回)")
    client: str = Field(
        default="console",
        description="客户端类型: console=控制台, product-a/product-b/...=各产品端",
    )

    @field_validator("client")
    @classmethod
    def _validate_client(cls, v: str) -> str:
        if not CLIENT_PATTERN.match(v or ""):
            raise ValueError('client 必须是 "console" 或 "product-<name>" 格式（如 product-a、product-b）')
        return v

    @model_validator(mode="after")
    def _validate_login_method(self):
        if self.password is None and self.code is None and self.mfa_challenge is None:
            raise ValueError("密码或验证码必填 (MFA 第二步可仅传 mfa_challenge)")
        return self


class ResetPasswordRequest(BaseModel):
    target: str = Field(..., description="手机号或邮箱")
    code: str = Field(..., min_length=4, max_length=8, description="验证码")
    new_password: str = Field(..., min_length=8, max_length=256, description="新密码")
    tenant_id: str | None = Field(default=None)
    client: str = Field(
        default="console",
        description="客户端类型: console=控制台, product-a/product-b/...=各产品端",
    )

    @field_validator("client")
    @classmethod
    def _validate_client(cls, v: str) -> str:
        if not CLIENT_PATTERN.match(v or ""):
            raise ValueError('client 必须是 "console" 或 "product-<name>" 格式（如 product-a、product-b）')
        return v

    @field_validator("new_password")
    @classmethod
    def _validate_password(cls, v: str) -> str:
        settings = get_settings()
        if len(v) < settings.password_min_length:
            raise ValueError(f"密码长度不能少于 {settings.password_min_length} 位")
        return v

    @model_validator(mode="after")
    def _validate_target(self):
        if not _is_phone(self.target):
            try:
                EmailStr._validate(self.target)
            except Exception:
                raise ValueError("请输入有效的手机号或邮箱")
        return self


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., description="刷新令牌")


class UserResponse(BaseModel):
    uid: str
    username: str
    email: str | None
    phone: str | None = None
    tenant_id: str
    role: str
    app_id: str | None = None
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None

    model_config = {"from_attributes": True}


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access Token 过期秒数")
    user: UserResponse


class MeResponse(UserResponse):
    pass


class SendCodeResponse(BaseModel):
    sent: bool = True
    expires_in: int = Field(description="验证码过期秒数")
    resend_after: int = Field(description="重发间隔秒数")

class MfaEnrollResponse(BaseModel):
    secret: str = Field(description="TOTP 共享密钥 (base32), 仅本次返回明文, 请立即扫码绑定")
    otpauth_uri: str = Field(description="otpauth:// 扫码 URI")


class MfaActivateRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=8, description="当前 TOTP 验证码, 用于确认绑定并激活 MFA")


class MfaEnrollRequest(BaseModel):
    password: str = Field(..., min_length=8, max_length=256, description="当前登录密码 (step-up 强验证, 防止会话被劫持后反绑 MFA)")


class MfaActivateResponse(BaseModel):
    mfa_enabled: bool = True
    recovery_codes: list[str] = Field(description="恢复码明文列表, 仅本次返回, 请妥善保存 (单码一次性消费)")


class MfaRecoveryCodesRequest(BaseModel):
    password: str = Field(..., min_length=8, max_length=256, description="当前登录密码 (step-up 强验证, 查看恢复码需重输密码)")


class MfaRecoveryCodesResponse(BaseModel):
    recovery_codes: list[str] = Field(description="恢复码明文列表, 仅本次返回")
    remaining: int = Field(description="剩余可用恢复码数量")


class MfaVerifyRequest(BaseModel):
    mfa_challenge: str = Field(..., description="/auth/login 第一步返回的 MFA 挑战令牌")
    code: str = Field(..., min_length=4, max_length=32, description="当前 TOTP 验证码, 或恢复码 (手机丢失时兜底)")


class MfaChallengeResponse(BaseModel):
    mfa_required: bool = True
    mfa_challenge: str = Field(description="5 分钟有效的 MFA 挑战令牌, 用于第二步换取正式 token")
    expires_in: int = Field(default=300, description="挑战令牌过期秒数")


class MfaStatusResponse(BaseModel):
    mfa_enabled: bool
    recovery_codes_remaining: int = Field(default=0, description="剩余可用恢复码数量")


class PasskeyOptionsResponse(BaseModel):
    """7.8.7 WebAuthn options + 服务端签名的 challenge token."""

    options: dict
    challenge_token: str


class PasskeyRegisterFinishRequest(BaseModel):
    credential: dict
    challenge_token: str


class PasskeyLoginBeginRequest(BaseModel):
    username: str


class PasskeyLoginFinishRequest(BaseModel):
    username: str
    credential: dict
    challenge_token: str


class PasskeyCredentialsResponse(BaseModel):
    credentials: list[dict]