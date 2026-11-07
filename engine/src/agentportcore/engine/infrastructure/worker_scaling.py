"""Worker 水平扩缩容管理 (实施方案 10.6 worker_scaling).

策略:
  - scale_up_queue_threshold: 队列积压超阈值 → 建议扩容
  - scale_down_idle_seconds: Worker 空闲超阈值 → 建议缩容
  - worker_heartbeat_ttl_seconds: 心跳超时后其他 Worker 可接管任务

本模块提供扩缩容决策建议 (供外部编排器/K8s HPA 消费),
实际 Worker 增减由部署层执行。

心跳存储支持两种模式:
  1. 内存模式 (默认, 单进程)
  2. PG 持久化模式 (多 Worker 共享, 支持故障接管)
"""
from __future__ import annotations

import time
from typing import Any

from loguru import logger


class WorkerScalingManager:
    """Worker 扩缩容决策管理器."""

    DEFAULT_CONFIG = {
        "scale_up_queue_threshold": 50,
        "scale_down_idle_seconds": 300,
        "worker_heartbeat_ttl_seconds": 60,
        "min_workers": 1,
        "max_workers": 100,
    }

    _pg_table_ready = False

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = {**self.DEFAULT_CONFIG, **(config or {})}
        self._worker_heartbeats: dict[str, float] = {}

    def record_heartbeat(self, worker_id: str) -> None:
        self._worker_heartbeats[worker_id] = time.monotonic()

    def get_alive_workers(self) -> list[str]:
        ttl = float(self._config["worker_heartbeat_ttl_seconds"])
        now = time.monotonic()
        return [wid for wid, ts in self._worker_heartbeats.items() if now - ts <= ttl]

    def get_expired_workers(self) -> list[str]:
        ttl = float(self._config["worker_heartbeat_ttl_seconds"])
        now = time.monotonic()
        return [wid for wid, ts in self._worker_heartbeats.items() if now - ts > ttl]

    async def _ensure_pg_table(self) -> Any:
        """确保 worker_heartbeats 表存在, 返回数据库连接池."""
        if WorkerScalingManager._pg_table_ready:
            from agentportcore.engine.infrastructure.checkpoint.shared_checkpointer import (
                get_shared_checkpointer,
            )
            return get_shared_checkpointer()

        try:
            from agentportcore.engine.config.settings import get_settings
            db_url = get_settings().database_url or ""
            if not db_url.startswith("postgresql"):
                return None

            clean_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
            clean_url = clean_url.replace("postgresql+psycopg://", "postgresql://")

            from psycopg import AsyncConnection
            from agentportcore.engine.infrastructure.postgres.connection import _SlowQueryAsyncCursor

            async with await AsyncConnection.connect(
                clean_url, cursor_factory=_SlowQueryAsyncCursor
            ) as conn:
                await conn.execute(
                    "CREATE TABLE IF NOT EXISTS worker_heartbeats ("
                    "worker_id TEXT PRIMARY KEY, "
                    "last_heartbeat TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
                    "status TEXT NOT NULL DEFAULT 'alive'"
                    ")"
                )
            WorkerScalingManager._pg_table_ready = True
            logger.info("[WorkerScaling] worker_heartbeats table ensured")
            return clean_url
        except Exception as exc:
            logger.warning(f"[WorkerScaling] ensure_pg_table failed: {exc}")
            return None

    async def record_heartbeat_pg(self, worker_id: str) -> bool:
        """持久化心跳到 PG (多 Worker 共享).

        Returns:
            True 表示已写入 PG, False 表示降级到内存
        """
        conn_info = await self._ensure_pg_table()
        if conn_info is None:
            self.record_heartbeat(worker_id)
            return False

        try:
            from psycopg import AsyncConnection
            from agentportcore.engine.infrastructure.postgres.connection import _SlowQueryAsyncCursor

            async with await AsyncConnection.connect(
                conn_info, cursor_factory=_SlowQueryAsyncCursor
            ) as conn:
                await conn.execute(
                    "INSERT INTO worker_heartbeats (worker_id, last_heartbeat, status) "
                    "VALUES (%s, NOW(), 'alive') "
                    "ON CONFLICT (worker_id) DO UPDATE SET last_heartbeat = NOW(), status = 'alive'",
                    (worker_id,),
                )
            return True
        except Exception as exc:
            logger.warning(f"[WorkerScaling] record_heartbeat_pg failed, fallback memory: {exc}")
            self.record_heartbeat(worker_id)
            return False

    async def get_alive_workers_pg(self) -> list[str]:
        """从 PG 读取存活 Worker (last_heartbeat 在 TTL 内)."""
        ttl = float(self._config["worker_heartbeat_ttl_seconds"])
        conn_info = await self._ensure_pg_table()
        if conn_info is None:
            return self.get_alive_workers()

        try:
            from psycopg import AsyncConnection
            from agentportcore.engine.infrastructure.postgres.connection import _SlowQueryAsyncCursor

            async with await AsyncConnection.connect(
                conn_info, cursor_factory=_SlowQueryAsyncCursor
            ) as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT worker_id FROM worker_heartbeats "
                        "WHERE last_heartbeat > NOW() - (%s || ' seconds')::interval "
                        "AND status = 'alive'",
                        (str(ttl),),
                    )
                    rows = await cur.fetchall()
                    return [r[0] for r in rows]
        except Exception as exc:
            logger.warning(f"[WorkerScaling] get_alive_workers_pg failed: {exc}")
            return self.get_alive_workers()

    async def get_expired_workers_pg(self) -> list[str]:
        """从 PG 读取过期 Worker (last_heartbeat 超过 TTL)."""
        ttl = float(self._config["worker_heartbeat_ttl_seconds"])
        conn_info = await self._ensure_pg_table()
        if conn_info is None:
            return self.get_expired_workers()

        try:
            from psycopg import AsyncConnection
            from agentportcore.engine.infrastructure.postgres.connection import _SlowQueryAsyncCursor

            async with await AsyncConnection.connect(
                conn_info, cursor_factory=_SlowQueryAsyncCursor
            ) as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT worker_id FROM worker_heartbeats "
                        "WHERE last_heartbeat <= NOW() - (%s || ' seconds')::interval",
                        (str(ttl),),
                    )
                    rows = await cur.fetchall()
                    return [r[0] for r in rows]
        except Exception as exc:
            logger.warning(f"[WorkerScaling] get_expired_workers_pg failed: {exc}")
            return self.get_expired_workers()

    def decide_scaling(
        self,
        *,
        queue_backlog: int,
        active_workers: int,
        idle_workers: int,
        longest_idle_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """根据当前队列与 Worker 状态给出扩缩容建议.

        Returns:
            {
              "action": "scale_up" | "scale_down" | "hold",
              "target_workers": int,
              "reason": str,
            }
        """
        scale_up_threshold = int(self._config["scale_up_queue_threshold"])
        scale_down_idle = float(self._config["scale_down_idle_seconds"])
        min_w = int(self._config["min_workers"])
        max_w = int(self._config["max_workers"])

        if queue_backlog > scale_up_threshold and active_workers < max_w:
            target = min(max_w, active_workers + max(1, queue_backlog // scale_up_threshold))
            return {
                "action": "scale_up",
                "target_workers": target,
                "reason": f"queue_backlog={queue_backlog} > threshold={scale_up_threshold}",
            }

        if idle_workers > 0 and longest_idle_seconds > scale_down_idle and active_workers > min_w:
            return {
                "action": "scale_down",
                "target_workers": max(min_w, active_workers - 1),
                "reason": f"idle_workers={idle_workers} idle_seconds={longest_idle_seconds:.0f} > {scale_down_idle}",
            }

        return {
            "action": "hold",
            "target_workers": active_workers,
            "reason": "within normal range",
        }

    def get_config(self) -> dict[str, Any]:
        return dict(self._config)


_scaling_instance: WorkerScalingManager | None = None


def get_worker_scaling_manager() -> WorkerScalingManager:
    global _scaling_instance
    if _scaling_instance is None:
        _scaling_instance = WorkerScalingManager()
    return _scaling_instance


__all__ = ["WorkerScalingManager", "get_worker_scaling_manager"]