from __future__ import annotations

import base64
import hashlib
import os
from typing import Final, Protocol, runtime_checkable

from agentportcore.engine.config.settings import get_settings
from cryptography.fernet import Fernet, InvalidToken
from loguru import logger

_DEV_ENVS: Final[frozenset[str]] = frozenset({"dev", "local", "test"})
_INVALID_TOKEN_MARK: Final[str] = ""


class SecretError(Exception):
    """密钥配置/解密失败，prod 下应阻断启动或拒绝写。"""


@runtime_checkable
class SecretManagerPort(Protocol):
    """7.10 密钥管理端口: 敏感字段加解密抽象, 本地 Fernet / 云 KMS 适配器按配置切换."""

    @property
    def ephemeral(self) -> bool: ...

    def encrypt(self, plaintext: str) -> str: ...

    def decrypt(self, ciphertext: str) -> str: ...


def is_prod(env: str) -> bool:
    return env not in _DEV_ENVS


class LocalFernetSecretManager:
    """本地 Fernet 对称加密适配器 (7.10 短期/默认).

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


# 向后兼容: 旧代码 / 测试直接引用 SecretManager 类
SecretManager = LocalFernetSecretManager


class KmsSecretManager:
    """云 KMS 适配器契约 (7.10 中期): 实现 SecretManagerPort 的基类。

    具体云厂商 (AWS KMS / 阿里云 KMS) 通过 register_secret_manager_adapter("kms", impl)
    注册; 未注册时选中 kms 将 fail-close (prod 拒绝启动, dev 抛出清晰错误)。
    子类需实现 encrypt / decrypt; ephemeral 恒为 False (KMS 托管密钥不落进程内)。
    """

    ephemeral = False

    def encrypt(self, plaintext: str) -> str:
        raise SecretError("KMS adapter not registered; implement encrypt()")

    def decrypt(self, ciphertext: str) -> str:
        raise SecretError("KMS adapter not registered; implement decrypt()")


_ADAPTERS: dict[str, type[SecretManagerPort]] = {
    "local": LocalFernetSecretManager,
    "kms": KmsSecretManager,
}


def register_secret_manager_adapter(name: str, cls: type[SecretManagerPort]) -> None:
    """注册云 KMS 等外部适配器; 同名覆盖 (测试用)。"""
    _ADAPTERS[name] = cls


_manager: SecretManagerPort | None = None


def get_secret_manager() -> SecretManagerPort:
    global _manager
    if _manager is None:
        s = get_settings()
        impl = getattr(s, "secret_manager_impl", "local") or "local"
        cls = _ADAPTERS.get(impl)
        if cls is None:
            raise SecretError(f"unknown secret_manager_impl={impl!r}; registered: {sorted(_ADAPTERS)}")
        raw = s.secret_master_key
        key = raw.get_secret_value() if hasattr(raw, "get_secret_value") else raw
        _manager = cls(key, s.app_env)  # type: ignore[call-arg]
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


def _raw_master_key() -> str:
    raw = get_settings().secret_master_key
    return raw.get_secret_value() if hasattr(raw, "get_secret_value") else (raw or "")


def get_pg_app_key() -> str:
    """统一 pgcrypto 主密钥 (7.6 / TDE 兜底).

    paradeDB:pg18 镜像不含 pg_tde 扩展, 不可为 TDE 单独重建镜像 (统一镜像约束).
    透明加密兜底方案: 所有 DB 连接 SET app.key (见 connection.py), 敏感列通过
    pgcrypto pgp_sym_encrypt 加密; app.key 与应用层 Fernet 主密钥同源, 保证
    密钥单一真源, 避免密钥 sprawl.

    优先级:
      1. PG_APP_KEY 环境变量显式覆盖 (便于运维独立轮换 DB 密钥);
      2. 由 secret_master_key 派生 (sha256), 与 Fernet 共享主密钥真源;
      3. 均未配置: dev/local/test 返回 "" (connection 仅告警, 加密列写 NULL);
         非 dev 抛 SecretError (由启动期拦截, fail-close).
    """
    explicit = os.environ.get("PG_APP_KEY", "")
    if explicit:
        return explicit
    master = _raw_master_key()
    if master:
        return hashlib.sha256(master.encode("utf-8")).hexdigest()
    env = get_settings().app_env
    if env in _DEV_ENVS:
        return ""
    raise SecretError(
        "no PG_APP_KEY and no secret_master_key — pgcrypto app.key unavailable; "
        "set AGENTPORTCORE_SECRET_MASTER_KEY (or PG_APP_KEY) for production"
    )
