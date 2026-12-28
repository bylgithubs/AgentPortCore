from __future__ import annotations

import json
import secrets
import time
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

# 恢复码: 10 个 8 位码 (4-4 分组), 去掉易混字符 0/O/1/I/L, 单码一次性消费
_RECOVERY_COUNT = 10
_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_RECOVERY_PART_LEN = 4
# 防重放: 已成功校验的 TOTP 码在窗口内不可重用 (±1 步长 = 60s + 余量)
_TOTP_REPLAY_TTL = 90
# 进程内已用码表: {uid: {normalized_code: expire_ts}}
_used_totp_codes: dict[str, dict[str, float]] = {}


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

    # ---------- TOTP 防重放 ----------
    def verify_totp_once(self, *, uid: str, secret: str, code: str) -> bool:
        """带防重放的 TOTP 校验: 同一码在窗口内只允许成功消费一次."""
        if not self.verify_totp(secret, code):
            return False
        normalized = (code or "").strip()
        if self._is_totp_used(uid, normalized):
            logger.warning("[mfa] TOTP 码重放拦截 uid=%s", uid)
            return False
        self._mark_totp_used(uid, normalized)
        return True

    @staticmethod
    def _is_totp_used(uid: str, code: str) -> bool:
        bucket = _used_totp_codes.get(uid)
        if not bucket:
            return False
        expire = bucket.get(code)
        if expire is None:
            return False
        if expire < time.time():
            bucket.pop(code, None)
            return False
        return True

    @staticmethod
    def _mark_totp_used(uid: str, code: str) -> None:
        bucket = _used_totp_codes.setdefault(uid, {})
        bucket[code] = time.time() + _TOTP_REPLAY_TTL
        now = time.time()
        if len(bucket) > 64:
            for k, v in list(bucket.items()):
                if v < now:
                    bucket.pop(k, None)

    # ---------- 恢复码 (手机丢失 / TOTP 设备不可用兜底) ----------
    @staticmethod
    def generate_recovery_codes() -> list[str]:
        codes: list[str] = []
        for _ in range(_RECOVERY_COUNT):
            raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(_RECOVERY_PART_LEN * 2))
            codes.append(f"{raw[:_RECOVERY_PART_LEN]}-{raw[_RECOVERY_PART_LEN:]}")
        return codes

    @staticmethod
    def normalize_recovery_code(code: str) -> str:
        return (code or "").replace("-", "").replace(" ", "").upper()

    def encrypt_recovery_codes(self, codes: list[str]) -> str:
        return get_secret_manager().encrypt(json.dumps(codes, ensure_ascii=False))

    def decrypt_recovery_codes(self, enc: str | None) -> list[str]:
        if not enc:
            return []
        try:
            raw = get_secret_manager().decrypt(enc)
            data = json.loads(raw)
            return [c for c in data if isinstance(c, str)] if isinstance(data, list) else []
        except (SecretError, json.JSONDecodeError) as exc:
            logger.error("[mfa] 解密恢复码失败: %s", exc)
            return []

    def consume_recovery_code(
        self, enc: str | None, code: str
    ) -> tuple[bool, list[str], str | None]:
        """校验并一次性消费一个恢复码.

        返回 (是否命中, 剩余码明文列表, 新加密串; 无剩余时为 None).
        """
        codes = self.decrypt_recovery_codes(enc)
        target = self.normalize_recovery_code(code)
        if not target:
            return False, codes, enc
        remaining: list[str] = []
        matched = False
        for c in codes:
            if not matched and self.normalize_recovery_code(c) == target:
                matched = True
                continue
            remaining.append(c)
        if not matched:
            return False, codes, enc
        new_enc = self.encrypt_recovery_codes(remaining) if remaining else None
        return True, remaining, new_enc


_mfa_service: MfaService | None = None


def get_mfa_service() -> MfaService:
    global _mfa_service
    if _mfa_service is None:
        _mfa_service = MfaService()
    return _mfa_service