from __future__ import annotations

import time
import uuid
from typing import Any

import jwt
from agentportcore.engine.config.settings import get_settings
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from loguru import logger


class AuthService:
    def __init__(self) -> None:
        settings = get_settings()
        self._hasher = PasswordHasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost,
            parallelism=settings.argon2_parallelism,
        )
        self._jwt_secret = settings.jwt_secret
        self._jwt_algorithm = settings.jwt_algorithm
        self._jwt_keys: dict[str, str] = dict(settings.jwt_keys or {})
        self._jwt_active_kid = settings.jwt_active_kid
        if self._jwt_active_kid and self._jwt_active_kid not in self._jwt_keys:
            logger.warning(
                "[auth] jwt_active_kid=%s 不在 jwt_keys 中, 回退使用 jwt_secret (不携带 kid)",
                self._jwt_active_kid,
            )
            self._jwt_active_kid = None
        self._access_expire_minutes = settings.jwt_access_expire_minutes
        self._refresh_expire_days = settings.jwt_refresh_expire_days
        self._service_token_max_ttl = settings.service_token_max_ttl_seconds
        self._service_token_default_ttl = settings.service_token_default_ttl_seconds

    def _signing_key(self) -> tuple[str, str | None]:
        """返回 (secret, kid); 配置了 kid 时使用轮换表中的密钥并在 header 携带 kid (7.10.3)。"""
        if self._jwt_active_kid and self._jwt_active_kid in self._jwt_keys:
            return self._jwt_keys[self._jwt_active_kid], self._jwt_active_kid
        return self._jwt_secret, None

    def _decode_key(self, token: str) -> str:
        """按 token header 的 kid 选取校验密钥; 无 kid 或未命中回退默认密钥 (向后兼容)。"""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError:
            return self._jwt_secret
        kid = header.get("kid")
        if kid and kid in self._jwt_keys:
            return self._jwt_keys[kid]
        return self._jwt_secret

    def hash_password(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify_password(self, password: str, password_hash: str | None) -> bool:
        if not password_hash:
            return False
        try:
            return self._hasher.verify(password_hash, password)
        except VerifyMismatchError:
            return False
        except Exception:
            logger.exception("密码验证异常")
            return False

    def create_access_token(
        self, *, uid: str, tenant_id: str, role: str, mfa_verified: bool = False
    ) -> str:
        now = time.time()
        expire = now + self._access_expire_minutes * 60
        payload: dict[str, Any] = {
            "sub": uid,
            "tenant_id": tenant_id,
            "role": role,
            "type": "access",
            "mfa_verified": bool(mfa_verified),
            "jti": uuid.uuid4().hex,
            "iat": now,
            "exp": expire,
        }
        secret, kid = self._signing_key()
        headers = {"kid": kid} if kid else None
        return jwt.encode(payload, secret, algorithm=self._jwt_algorithm, headers=headers)

    def create_refresh_token(
        self, *, uid: str, tenant_id: str, mfa_verified: bool = False
    ) -> str:
        now = time.time()
        expire = now + self._refresh_expire_days * 86400
        payload: dict[str, Any] = {
            "sub": uid,
            "tenant_id": tenant_id,
            "type": "refresh",
            "mfa_verified": bool(mfa_verified),
            "jti": uuid.uuid4().hex,
            "iat": now,
            "exp": expire,
        }
        secret, kid = self._signing_key()
        headers = {"kid": kid} if kid else None
        return jwt.encode(payload, secret, algorithm=self._jwt_algorithm, headers=headers)

    def decode_token(self, token: str) -> dict[str, Any] | None:
        try:
            payload = jwt.decode(
                token,
                self._decode_key(token),
                algorithms=[self._jwt_algorithm],
            )
            return payload
        except jwt.ExpiredSignatureError:
            return None
        except jwt.InvalidTokenError:
            return None

    def sign_token(self, payload: dict[str, Any]) -> str:
        """统一签发入口 (7.7.7): 复用 kid 轮换密钥签名, 业务侧不得直接持有 jwt_secret 自签。"""
        secret, kid = self._signing_key()
        headers = {"kid": kid} if kid else None
        return jwt.encode(payload, secret, algorithm=self._jwt_algorithm, headers=headers)

    @property
    def access_expire_seconds(self) -> int:
        return self._access_expire_minutes * 60

    def create_mfa_challenge_token(self, *, uid: str, tenant_id: str) -> str:
        """7.8.1 MFA 挑战令牌: 密码校验通过但二次因子未完成时签发, 有效期 5 分钟, 仅用于换取正式 token."""
        now = time.time()
        expire = now + 5 * 60
        payload: dict[str, Any] = {
            "sub": uid,
            "tenant_id": tenant_id,
            "type": "mfa_challenge",
            "jti": uuid.uuid4().hex,
            "iat": now,
            "exp": expire,
        }
        secret, kid = self._signing_key()
        headers = {"kid": kid} if kid else None
        return jwt.encode(payload, secret, algorithm=self._jwt_algorithm, headers=headers)

    def create_service_token(
        self,
        *,
        uid: str,
        scopes: list[str],
        tenant_id: str,
        ttl_seconds: int | None = None,
    ) -> str:
        """7.7.7 签发服务账号令牌: 短 TTL (<= max) + scope 白名单 + tenant 绑定, 复用 kid 轮换密钥。

        禁止业务侧自签, 统一由此入口签发 (供内部服务账号、MCP client、SDK 调 authz-service 使用)。
        """
        now = time.time()
        requested = ttl_seconds if ttl_seconds and ttl_seconds > 0 else self._service_token_default_ttl
        if requested > self._service_token_max_ttl:
            logger.warning(
                "[auth] service token ttl=%ds exceeds max %ds, clamped",
                requested,
                self._service_token_max_ttl,
            )
            requested = self._service_token_max_ttl
        expire = now + requested
        payload: dict[str, Any] = {
            "sub": uid,
            "tenant_id": tenant_id,
            "type": "service",
            "scope": list(scopes or []),
            "jti": uuid.uuid4().hex,
            "iat": now,
            "exp": expire,
        }
        secret, kid = self._signing_key()
        headers = {"kid": kid} if kid else None
        return jwt.encode(payload, secret, algorithm=self._jwt_algorithm, headers=headers)

    def verify_service_token(
        self,
        token: str,
        *,
        required_scope: str | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        """7.7.7 校验服务账号令牌: type=service + 可选 scope / tenant 绑定校验, 失败返回 None (fail-close)。"""
        payload = self.decode_token(token)
        if not payload or payload.get("type") != "service":
            return None
        if required_scope and required_scope not in (payload.get("scope") or []):
            return None
        if tenant_id and payload.get("tenant_id") != tenant_id:
            return None
        return payload


_auth_service: AuthService | None = None


def get_auth_service() -> AuthService:
    global _auth_service
    if _auth_service is None:
        _auth_service = AuthService()
    return _auth_service
