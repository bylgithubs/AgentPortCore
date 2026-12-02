from __future__ import annotations

from typing import Any

import pyotp
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from agentportcore.engine.infrastructure.secret_manager import (
    SecretError,
    get_secret_manager,
)
from loguru import logger

_MFA_ISSUER = "AgentPortCore"
_TOTP_WINDOW = 1


class MfaServiceError(Exception):
    """MFA 配置/校验失败。"""


class MfaService:
    """7.8.1 TOTP 多因素认证.

    - secret 以 base32 生成, 经 SecretManager Fernet 加密后落盘 (mfa_secret 列)
    - 校验采用 ±1 步长窗口容忍时钟漂移
    - 登录两步: 密码通过 → 签发 mfa_challenge token (5min) → 校验 TOTP 通过后换发正式 token
    - 7.8.6 开发态 dev_skip_mfa 开启时跳过 TOTP 校验 (仅 dev/local/test)
    """

    def __init__(self) -> None:
        settings = get_settings()
        self._dev_skip = settings.dev_skip_mfa and settings.app_env in {"dev", "local", "test"}

    def generate_secret(self) -> str:
        return pyotp.random_base32()

    def build_provisioning_uri(self, *, account_name: str, secret: str) -> str:
        return pyotp.TOTP(secret).provisioning_uri(name=account_name, issuer_name=_MFA_ISSUER)

    def verify_totp(self, secret: str, code: str) -> bool:
        if self._dev_skip:
            logger.warning("[mfa] dev_skip_mfa 开启, 跳过 TOTP 校验")
            return True
        if not secret or not code:
            return False
        try:
            return pyotp.TOTP(secret).verify(code, valid_window=_TOTP_WINDOW)
        except Exception:
            logger.exception("[mfa] TOTP verify exception")
            return False

    def encrypt_secret(self, secret: str) -> str:
        return get_secret_manager().encrypt(secret)

    def decrypt_secret(self, secret_enc: str | None) -> str:
        if not secret_enc:
            return ""
        try:
            return get_secret_manager().decrypt(secret_enc)
        except SecretError as exc:
            logger.error("[mfa] 解密 mfa_secret 失败: %s", exc)
            return ""

    def create_challenge_token(self, *, uid: str, tenant_id: str) -> str:
        return get_auth_service().create_mfa_challenge_token(uid=uid, tenant_id=tenant_id)

    def verify_challenge_token(self, token: str) -> dict[str, Any] | None:
        payload = get_auth_service().decode_token(token)
        if payload is None or payload.get("type") != "mfa_challenge":
            return None
        return payload


_mfa_service: MfaService | None = None


def get_mfa_service() -> MfaService:
    global _mfa_service
    if _mfa_service is None:
        _mfa_service = MfaService()
    return _mfa_service
