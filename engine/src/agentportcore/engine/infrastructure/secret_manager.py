from __future__ import annotations

import base64
from typing import Final

from agentportcore.engine.config.settings import get_settings
from cryptography.fernet import Fernet, InvalidToken
from loguru import logger

_DEV_ENVS: Final[frozenset[str]] = frozenset({"dev", "local", "test"})
_INVALID_TOKEN_MARK: Final[str] = ""


class SecretError(Exception):
    """密钥配置/解密失败，prod 下应阻断启动或拒绝写。"""


class SecretManager:
    """对称加密门面 (7.10): Fernet 加密落盘敏感字段。

    - prod: secret_master_key 缺失或非法 → raise SecretError (由启动期拦截)
    - dev/local/test: 未配置主密钥时生成进程内临时密钥 (重启失效, 仅便于本地联调)
    """

    def __init__(self, master_key: str | None, env: str) -> None:
        self._env = env
        if master_key:
            try:
                self._fernet = Fernet(master_key.encode("utf-8"))
                self._ephemeral = False
            except Exception as exc:
                raise SecretError(f"invalid secret_master_key: {exc}") from exc
        elif env in _DEV_ENVS:
            self._fernet = Fernet(Fernet.generate_key())
            self._ephemeral = True
            logger.warning(
                "[secret] no secret_master_key configured in %s env — using ephemeral key (data unreadable after restart)",
                env,
            )
        else:
            raise SecretError(
                "secret_master_key is required in non-dev env; set AGENTPORTCORE_SECRET_MASTER_KEY"
            )

    @property
    def ephemeral(self) -> bool:
        return self._ephemeral

    def encrypt(self, plaintext: str) -> str:
        if plaintext is None or plaintext == "":
            return ""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise SecretError("decrypt failed: invalid token or wrong master key") from exc


def is_prod(env: str) -> bool:
    return env not in _DEV_ENVS


_manager: SecretManager | None = None


def get_secret_manager() -> SecretManager:
    global _manager
    if _manager is None:
        s = get_settings()
        raw = s.secret_master_key
        key = raw.get_secret_value() if hasattr(raw, "get_secret_value") else raw
        _manager = SecretManager(key, s.app_env)
    return _manager


def reset_secret_manager() -> None:
    """测试用: 重置单例。"""
    global _manager
    _manager = None


def is_fernet_token(value: str) -> bool:
    """判断字符串是否为 Fernet 密文 (用于兼容历史明文数据的探测)。"""
    if not value or len(value) < 20:
        return False
    try:
        base64.urlsafe_b64decode(value.encode("utf-8") + b"===")
        return value[:1] in ("g", "Z")
    except Exception:
        return False