from __future__ import annotations

from datetime import UTC, datetime, timedelta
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
        self._access_expire_minutes = settings.jwt_access_expire_minutes
        self._refresh_expire_days = settings.jwt_refresh_expire_days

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

    def create_access_token(self, *, uid: str, tenant_id: str, role: str) -> str:
        now = datetime.now(UTC)
        expire = now + timedelta(minutes=self._access_expire_minutes)
        payload: dict[str, Any] = {
            "sub": uid,
            "tenant_id": tenant_id,
            "role": role,
            "type": "access",
            "iat": now,
            "exp": expire,
        }
        return jwt.encode(payload, self._jwt_secret, algorithm=self._jwt_algorithm)

    def create_refresh_token(self, *, uid: str, tenant_id: str) -> str:
        now = datetime.now(UTC)
        expire = now + timedelta(days=self._refresh_expire_days)
        payload: dict[str, Any] = {
            "sub": uid,
            "tenant_id": tenant_id,
            "type": "refresh",
            "iat": now,
            "exp": expire,
        }
        return jwt.encode(payload, self._jwt_secret, algorithm=self._jwt_algorithm)

    def decode_token(self, token: str) -> dict[str, Any] | None:
        try:
            payload = jwt.decode(
                token,
                self._jwt_secret,
                algorithms=[self._jwt_algorithm],
            )
            return payload
        except jwt.ExpiredSignatureError:
            return None
        except jwt.InvalidTokenError:
            return None

    @property
    def access_expire_seconds(self) -> int:
        return self._access_expire_minutes * 60


_auth_service: AuthService | None = None


def get_auth_service() -> AuthService:
    global _auth_service
    if _auth_service is None:
        _auth_service = AuthService()
    return _auth_service