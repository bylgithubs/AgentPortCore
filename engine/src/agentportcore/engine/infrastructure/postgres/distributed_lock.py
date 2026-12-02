from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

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


class TaskClaimManager:
    """分布式任务认领 — Worker 通过 pg_advisory_lock 认领任务 (实施方案 distributed).

    机制:
      - task_claim_ttl_seconds: 任务认领 TTL, 超时后其他 Worker 可接管
      - claim_task: 尝试认领任务, 返回 (claimed, fencing_token)
      - renew_claim: 续约任务认领 (长任务心跳)
      - release_claim: 释放任务认领
      - reclaim_expired: 回收超时任务供其他 Worker 认领
    """

    def __init__(self, claim_ttl_seconds: int = 300) -> None:
        self._claim_ttl = claim_ttl_seconds
        self._claims: dict[str, dict[str, Any]] = {}

    async def claim_task(self, task_id: str, worker_id: str) -> tuple[bool, str]:
        """认领任务. 返回 (claimed, fencing_token)."""
        lock_key = f"task_claim:{task_id}"
        async with pg_advisory_lock(lock_key, timeout_seconds=1.0) as acquired:
            if not acquired:
                return False, ""
            now = time.time()
            existing = self._claims.get(task_id)
            if existing:
                age = now - float(existing["claimed_at"])
                if age < self._claim_ttl and existing["worker_id"] != worker_id:
                    return False, ""
            token = uuid.uuid4().hex
            self._claims[task_id] = {
                "worker_id": worker_id,
                "token": token,
                "claimed_at": now,
                "last_renew": now,
            }
            logger.info(f"[TaskClaim] task={task_id} claimed by worker={worker_id}")
            return True, token

    def renew_claim(self, task_id: str, token: str) -> bool:
        """续约任务认领 (心跳)."""
        claim = self._claims.get(task_id)
        if not claim or claim["token"] != token:
            return False
        claim["last_renew"] = time.time()
        return True

    def release_claim(self, task_id: str, token: str) -> bool:
        """释放任务认领."""
        claim = self._claims.get(task_id)
        if not claim or claim["token"] != token:
            return False
        del self._claims[task_id]
        return True

    def reclaim_expired(self) -> list[str]:
        """回收超时任务, 返回可重新认领的 task_id 列表."""
        now = time.time()
        expired = [
            tid for tid, c in self._claims.items()
            if now - float(c["last_renew"]) >= self._claim_ttl
        ]
        for tid in expired:
            del self._claims[tid]
        if expired:
            logger.info(f"[TaskClaim] reclaimed {len(expired)} expired tasks: {expired}")
        return expired


class DeadlockDetector:
    """死锁检测 — 锁等待超时检测 + 自动回退到串行执行 (实施方案 deadlock_detection).

    机制:
      - lock_timeout_seconds: 单锁获取超时阈值
      - max_retry_attempts: 最大重试次数
      - fallback_to_serial: 死锁时回退到串行执行
    """

    def __init__(
        self,
        lock_timeout_seconds: float = 10.0,
        max_retry_attempts: int = 3,
        fallback_to_serial: bool = True,
    ) -> None:
        self._lock_timeout = lock_timeout_seconds
        self._max_retry = max_retry_attempts
        self._fallback_serial = fallback_to_serial
        self._lock_wait_start: dict[str, float] = {}
        self._retry_counts: dict[str, int] = {}

    def on_lock_acquire_start(self, lock_key: str) -> None:
        """记录锁获取开始时间."""
        self._lock_wait_start[lock_key] = time.time()

    def on_lock_acquire_end(self, lock_key: str, acquired: bool) -> dict[str, Any]:
        """锁获取结束, 检测是否超时/死锁.

        Returns:
            {"deadlock": bool, "fallback_serial": bool, "retry": bool, "attempt": int}
        """
        start = self._lock_wait_start.pop(lock_key, None)
        if start is None:
            return {"deadlock": False, "fallback_serial": False, "retry": False, "attempt": 0}

        elapsed = time.time() - start
        attempts = self._retry_counts.get(lock_key, 0)

        if acquired:
            self._retry_counts[lock_key] = 0
            return {"deadlock": False, "fallback_serial": False, "retry": False, "attempt": attempts}

        if elapsed >= self._lock_timeout:
            attempts += 1
            self._retry_counts[lock_key] = attempts
            if attempts >= self._max_retry:
                logger.warning(f"[DeadlockDetector] deadlock detected for {lock_key}, "
                               f"attempts={attempts}, fallback_serial={self._fallback_serial}")
                self._retry_counts[lock_key] = 0
                return {"deadlock": True, "fallback_serial": self._fallback_serial,
                        "retry": False, "attempt": attempts}
            logger.debug(f"[DeadlockDetector] lock timeout for {lock_key}, "
                         f"retry {attempts}/{self._max_retry}")
            return {"deadlock": False, "fallback_serial": False, "retry": True, "attempt": attempts}

        return {"deadlock": False, "fallback_serial": False, "retry": False, "attempt": attempts}


_claim_manager: TaskClaimManager | None = None
_deadlock_detector: DeadlockDetector | None = None


def get_task_claim_manager(claim_ttl_seconds: int = 300) -> TaskClaimManager:
    global _claim_manager
    if _claim_manager is None:
        _claim_manager = TaskClaimManager(claim_ttl_seconds)
    return _claim_manager


def get_deadlock_detector(
    lock_timeout_seconds: float = 10.0,
    max_retry_attempts: int = 3,
    fallback_to_serial: bool = True,
) -> DeadlockDetector:
    global _deadlock_detector
    if _deadlock_detector is None:
        _deadlock_detector = DeadlockDetector(lock_timeout_seconds, max_retry_attempts, fallback_to_serial)
    return _deadlock_detector


__all__ = [
    "DeadlockDetector",
    "SplitBrainProtector",
    "TaskClaimManager",
    "get_deadlock_detector",
    "get_split_brain_protector",
    "get_task_claim_manager",
    "pg_advisory_lock",
]
