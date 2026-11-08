from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from agentportcore.engine.config.settings import get_settings


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=128, description="用户名")
    email: EmailStr = Field(..., description="登录邮箱")
    password: str = Field(..., min_length=8, max_length=256, description="密码")
    tenant_id: str | None = Field(
        default=None,
        description="租户ID；多租户模式下必填，单租户模式下使用默认 global",
    )

    @field_validator("password")
    @classmethod
    def _validate_password(cls, v: str) -> str:
        settings = get_settings()
        if len(v) < settings.password_min_length:
            raise ValueError(f"密码长度不能少于 {settings.password_min_length} 位")
        return v


class LoginRequest(BaseModel):
    email: EmailStr = Field(..., description="登录邮箱")
    password: str = Field(..., description="密码")
    tenant_id: str | None = Field(
        default=None,
        description="租户ID；多租户模式下必填，单租户模式下使用默认 global",
    )


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., description="刷新令牌")


class UserResponse(BaseModel):
    uid: str
    username: str
    email: str | None
    tenant_id: str
    role: str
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