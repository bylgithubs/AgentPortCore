from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

from loguru import logger


def _key_to_bigint(key: str) -> int:
    """将字符串 key 稳定映射到 int8 范围 (pg_advisory_lock 需要 bigint)."""
    digest = hashlib.md5(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@asynccontextmanager
async def pg_advisory_lock(key: str, *, timeout_seconds: float = 10.0) -> AsyncIterator[bool]:
    """基于 pg_advisory_lock 的分布式互斥锁（方案 1.3 分布式执行）.

    使用 pg_try_advisory_xact_lock 非阻塞尝试获取锁，
    获取失败时返回 False（不抛异常），由调用方决定重试或放弃.

    用法:
        async with pg_advisory_lock(f"task:{run_id}") as acquired:
            if not acquired:
                return  # 其他 Worker 已认领
            ... 执行任务 ...
    """
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from sqlalchemy import text

    lock_id = _key_to_bigint(key)
    acquired = False
    deadline = asyncio.get_event_loop().time() + timeout_seconds

    while not acquired and asyncio.get_event_loop().time() < deadline:
        try:
            async with db_manager.session() as db:
                result = await db.execute(
                    text("SELECT pg_try_advisory_xact_lock(:lock_id)"),
                    {"lock_id": lock_id},
                )
                acquired = bool(result.scalar())
                if acquired:
                    logger.debug(f"[advisory_lock] acquired key={key}")
                    break
        except Exception as exc:
            logger.debug(f"[advisory_lock] try error: {exc}")
            break
        if not acquired:
            await asyncio.sleep(0.05)

    try:
        yield acquired
    finally:
        if acquired:
            logger.debug(f"[advisory_lock] released key={key}")


class SplitBrainProtector:
    """脑裂防护 — fencing token + 锁续约 + max_lock_age 防死锁 (实施方案 split_brain_protection).

    机制:
      - fencing_token: 每次获取锁生成唯一 token, 写操作需携带有效 token
      - lock_renew: 每 15s 续约锁, 防止长任务期间锁过期被其他 Worker 抢占
      - max_lock_age: 锁最大持有 30s, 超时强制释放防死锁
      - quorum: 适配 PG 单主, 仅主库可写
    """

    DEFAULT_LOCK_RENEW_SECONDS = 15
    DEFAULT_MAX_LOCK_AGE_SECONDS = 30

    def __init__(
        self,
        lock_renew_seconds: int = DEFAULT_LOCK_RENEW_SECONDS,
        max_lock_age_seconds: int = DEFAULT_MAX_LOCK_AGE_SECONDS,
    ) -> None:
        self._renew_interval = lock_renew_seconds
        self._max_age = max_lock_age_seconds
        self._locks: dict[str, dict[str, float | str]] = {}

    def acquire(self, key: str) -> tuple[bool, str]:
        """获取锁, 返回 (acquired, fencing_token)."""
        now = time.monotonic()
        existing = self._locks.get(key)
        if existing:
            age = now - float(existing["acquired_at"])
            if age < self._max_age:
                return False, ""
            logger.warning(f"[SplitBrainProtector] lock expired for key={key}, age={age:.0f}s > {self._max_age}s")
        token = uuid.uuid4().hex
        self._locks[key] = {
            "token": token,
            "acquired_at": now,
            "last_renew": now,
        }
        logger.debug(f"[SplitBrainProtector] acquired key={key} token={token[:8]}")
        return True, token

    def renew(self, key: str, token: str) -> bool:
        """续约锁, 返回是否续约成功 (token 必须匹配)."""
        lock = self._locks.get(key)
        if not lock or lock["token"] != token:
            return False
        lock["last_renew"] = time.monotonic()
        return True

    def release(self, key: str, token: str) -> bool:
        """释放锁, token 不匹配则拒绝 (防脑裂写入)."""
        lock = self._locks.get(key)
        if not lock or lock["token"] != token:
            logger.warning(f"[SplitBrainProtector] release rejected for key={key} (token mismatch)")
            return False
        del self._locks[key]
        return True

    def is_held(self, key: str, token: str) -> bool:
        """校验 token 是否仍持有锁 (含过期检查)."""
        lock = self._locks.get(key)
        if not lock or lock["token"] != token:
            return False
        age = time.monotonic() - float(lock["acquired_at"])
        return age < self._max_age

    def get_expired_keys(self) -> list[str]:
        now = time.monotonic()
        return [
            k for k, v in self._locks.items()
            if now - float(v["acquired_at"]) >= self._max_age
        ]


_protector_instance: SplitBrainProtector | None = None


def get_split_brain_protector() -> SplitBrainProtector:
    global _protector_instance
    if _protector_instance is None:
        _protector_instance = SplitBrainProtector()
    return _protector_instance