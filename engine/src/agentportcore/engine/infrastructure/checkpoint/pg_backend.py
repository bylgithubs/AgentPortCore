from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime


def _safe_json(v):
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str | bytes):
        try:
            return json.loads(v)
        except Exception:
            return None
    return None


import uuid
from dataclasses import dataclass, field
from typing import Any

BaseCheckpointSaver: Any = object

try:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    _HAS_BASE = True
except ImportError:
    _HAS_BASE = False

from agentportcore.engine.infrastructure.checkpoint.delta_checkpoint import (
    DeltaCheckpointStore,
    _hash_state,
)
from loguru import logger
from sqlalchemy import text


@dataclass
class StoredCheckpoint:
    checkpoint_id: str
    thread_id: str
    parent_id: str | None
    state: dict[str, Any]
    sha256: str
    is_full: bool
    created_at: float = field(default_factory=lambda: datetime.now(UTC).timestamp())


class PgCheckpointBackend(BaseCheckpointSaver if _HAS_BASE else object):
    """PostgreSQL Checkpoint 持久化后端.

    实现 LangGraph BaseCheckpointSaver 接口（aget_tuple / aput / ...），
    同时保留 save/load 原生方法供 AgentPortCore checkpoint 使用。
    使用 SQLAlchemy AsyncSession 对接 db_manager.session()。
    PostgreSQL 不可用时自动降级为内存存储（DeltaCheckpointStore）。
    """

    def __init__(self) -> None:
        self._memory_store = DeltaCheckpointStore()
        self._use_pg = False
        self._init_lock = asyncio.Lock()
        self._initialized = False

    async def initialize(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager

                await db_manager.ensure_initialized()

                async with db_manager.session() as session:
                    await session.execute(text(
                        "ALTER TABLE agent_checkpoints ADD COLUMN IF NOT EXISTS metadata jsonb DEFAULT '{}'::jsonb"
                    ))

                self._use_pg = True
                logger.info("PgCheckpointBackend: PostgreSQL backend enabled")
            except Exception as exc:
                logger.warning(f"PgCheckpointBackend: PostgreSQL unavailable ({exc}), using in-memory fallback")
                self._use_pg = False
            self._initialized = True

    async def save(
        self,
        *,
        thread_id: str,
        checkpoint_id: str | None = None,
        state: dict[str, Any],
        parent_id: str | None = None,
        full: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        if checkpoint_id is None:
            checkpoint_id = f"cp_{uuid.uuid4().hex[:16]}"

        if not self._use_pg:
            self._memory_store.save(thread_id, checkpoint_id, state, full=full)
            return checkpoint_id

        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            sha256 = _hash_state(state)
            full_state = state if full or parent_id is None else None

            async with db_manager.session() as session:
                await session.execute(
                    text("""
                        INSERT INTO agent_checkpoints
                            (checkpoint_id, thread_id, parent_id, full_state, state_sha256, is_full, created_at, metadata)
                        VALUES (:checkpoint_id, :thread_id, :parent_id, :full_state, :sha256, :is_full, :created_at, :metadata)
                        ON CONFLICT (checkpoint_id) DO NOTHING
                    """),
                    {
                        "checkpoint_id": checkpoint_id,
                        "thread_id": thread_id,
                        "parent_id": parent_id,
                        "full_state": json.dumps(full_state, default=str) if full_state else None,
                        "sha256": sha256,
                        "is_full": full,
                        "created_at": datetime.now(UTC),
                        "metadata": json.dumps(metadata or {}, default=str),
                    },
                )
            return checkpoint_id
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.save PG error: {exc}, falling back to memory")
            self._memory_store.save(thread_id, checkpoint_id, state, full=full)
            return checkpoint_id

    async def load(self, *, thread_id: str, checkpoint_id: str | None = None) -> dict[str, Any] | None:
        if not self._use_pg:
            return self._memory_store.load(thread_id, checkpoint_id)

        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.session() as session:
                if checkpoint_id is not None:
                    result = await session.execute(
                        text("SELECT full_state, metadata FROM agent_checkpoints WHERE checkpoint_id = :cid"),
                        {"cid": checkpoint_id},
                    )
                    row = result.fetchone()
                    if row and row[0]:
                        return _safe_json(row[0])

                result = await session.execute(
                    text("""
                        SELECT checkpoint_id, parent_id, full_state, is_full, metadata
                        FROM agent_checkpoints
                        WHERE thread_id = :tid
                        ORDER BY created_at ASC
                    """),
                    {"tid": thread_id},
                )
                rows = result.fetchall()

                if not rows:
                    return None

                chain = [
                    {
                        "checkpoint_id": r[0],
                        "parent_id": r[1],
                        "full_state": r[2],
                        "is_full": r[3],
                        "metadata": r[4] if len(r) > 4 else {},
                    }
                    for r in rows
                ]

                base_state: dict[str, Any] = {}
                for r in chain:
                    if r["is_full"] and r["full_state"]:
                        base_state = _safe_json(r["full_state"])

                if checkpoint_id is not None:
                    target_chain = []
                    for r in chain:
                        target_chain.append(r)
                        if r["checkpoint_id"] == checkpoint_id:
                            break
                    chain = target_chain

                if chain and chain[-1]["is_full"] and chain[-1]["full_state"]:
                    return _safe_json(chain[-1]["full_state"])

                state = base_state if isinstance(base_state, dict) else _safe_json(base_state)
                for r in chain:
                    if r["full_state"] and r["is_full"]:
                        state = _safe_json(r["full_state"])
                return state
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.load PG error: {exc}, falling back to memory")
            return self._memory_store.load(thread_id, checkpoint_id)

    async def list_checkpoints(self, *, thread_id: str, limit: int = 50) -> list[dict[str, Any]]:
        if not self._use_pg:
            return self._memory_store.list_checkpoints(thread_id, limit)

        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.session() as session:
                result = await session.execute(
                    text("""
                        SELECT checkpoint_id, parent_id, state_sha256, is_full, created_at
                        FROM agent_checkpoints
                        WHERE thread_id = :tid
                        ORDER BY created_at DESC
                        LIMIT :lim
                    """),
                    {"tid": thread_id, "lim": limit},
                )
                rows = result.fetchall()
                return [
                    {
                        "checkpoint_id": r[0],
                        "parent_id": r[1],
                        "state_sha256": r[2],
                        "is_full": r[3],
                        "created_at": r[4],
                    }
                    for r in rows
                ]
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.list_checkpoints PG error: {exc}")
            return self._memory_store.list_checkpoints(thread_id, limit)

    async def info(self, *, thread_id: str) -> dict[str, Any]:
        cps = await self.list_checkpoints(thread_id=thread_id, limit=10)
        return {
            "thread_id": thread_id,
            "checkpoint_count": len(cps),
            "latest": cps[0] if cps else None,
            "use_pg": self._use_pg,
        }

    async def delete_thread(self, *, thread_id: str) -> int:
        if not self._use_pg:
            self._memory_store._threads.pop(thread_id, None)
            self._memory_store._bases.pop(thread_id, None)
            return 0

        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.session() as session:
                result = await session.execute(
                    text("DELETE FROM agent_checkpoints WHERE thread_id = :tid"),
                    {"tid": thread_id},
                )
                return result.rowcount or 0
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.delete_thread PG error: {exc}")
            return 0


    async def evict_expired(self, *, ttl_seconds: int) -> int:
        if not self._use_pg:
            cutoff = time.time() - ttl_seconds
            self._memory_store._version_lock = getattr(self._memory_store, '_version_lock', __import__('threading').Lock())
            with self._memory_store._version_lock:
                self._memory_store._base_versions = {
                    tid: [(ts, sid, st) for ts, sid, st in versions if ts >= cutoff]
                    for tid, versions in self._memory_store._base_versions.items()
                }
            return 0
        cutoff_ts = time.time() - ttl_seconds
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            async with db_manager.session() as session:
                result = await session.execute(
                    text("DELETE FROM agent_checkpoints WHERE created_at < :cutoff"),
                    {"cutoff": cutoff_ts},
                )
                deleted = result.rowcount or 0
                if deleted > 0:
                    logger.info(f"PgCheckpointBackend.evict_expired: deleted {deleted} checkpoints (TTL={ttl_seconds}s)")
                return deleted
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.evict_expired PG error: {exc}")
            return 0

    async def evict_old_versions(self, *, keep_per_thread: int) -> int:
        if not self._use_pg:
            self._memory_store._version_lock = getattr(self._memory_store, '_version_lock', __import__('threading').Lock())
            with self._memory_store._version_lock:
                for tid, versions in list(self._memory_store._base_versions.items()):
                    if len(versions) > keep_per_thread:
                        self._memory_store._base_versions[tid] = versions[-keep_per_thread:]
            return 0
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            async with db_manager.session() as session:
                await session.execute(text(
                    "DELETE FROM agent_checkpoints WHERE checkpoint_id NOT IN ("
                    "  SELECT checkpoint_id FROM ("
                    "    SELECT checkpoint_id, ROW_NUMBER() OVER (PARTITION BY thread_id ORDER BY created_at DESC) AS rn "
                    "    FROM agent_checkpoints"
                    "  ) ranked WHERE rn <= :keep"
                    ")"
                ), {"keep": keep_per_thread})
                result = await session.execute(text("SELECT COUNT(*) FROM agent_checkpoints"))
                remaining = result.scalar() or 0
                logger.info(f"PgCheckpointBackend.evict_old_versions: keep={keep_per_thread}/thread, remaining={remaining}")
                return remaining
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.evict_old_versions PG error: {exc}")
            return 0


    async def soft_delete_thread(self, thread_id: str) -> int:
        if not self._use_pg:
            versions = self._memory_store._base_versions.get(thread_id, [])
            self._memory_store._base_versions.pop(thread_id, None)
            return len(versions)
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            async with db_manager.session() as session:
                result = await session.execute(
                    text("UPDATE agent_checkpoints SET deleted_at = :ts WHERE thread_id = :tid AND deleted_at IS NULL"),
                    {"ts": time.time(), "tid": thread_id},
                )
                deleted = result.rowcount or 0
                logger.info(f"PgCheckpointBackend.soft_delete_thread: thread={thread_id}, soft-marked={deleted}")
                return deleted
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.soft_delete_thread error: {exc}")
            return 0

    async def restore_thread_from_trash(self, thread_id: str) -> int:
        if not self._use_pg:
            return 0
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            async with db_manager.session() as session:
                result = await session.execute(
                    text("UPDATE agent_checkpoints SET deleted_at = NULL WHERE thread_id = :tid AND deleted_at IS NOT NULL"),
                    {"tid": thread_id},
                )
                restored = result.rowcount or 0
                logger.info(f"PgCheckpointBackend.restore_thread_from_trash: thread={thread_id}, restored={restored}")
                return restored
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.restore_thread_from_trash error: {exc}")
            return 0

    async def purge_soft_deleted(self, *, grace_days: int = 7) -> int:
        if not self._use_pg:
            return 0
        cutoff = time.time() - grace_days * 86400
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            async with db_manager.session() as session:
                result = await session.execute(
                    text("DELETE FROM agent_checkpoints WHERE deleted_at IS NOT NULL AND deleted_at < :cutoff"),
                    {"cutoff": cutoff},
                )
                purged = result.rowcount or 0
                if purged > 0:
                    logger.info(f"PgCheckpointBackend.purge_soft_deleted: purged={purged} (grace={grace_days}d)")
                return purged
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.purge_soft_deleted error: {exc}")
            return 0

    async def run_janitor(self, *, ttl_seconds: int, keep_per_thread: int) -> dict[str, int]:
        expired = await self.evict_expired(ttl_seconds=ttl_seconds)
        versions = await self.evict_old_versions(keep_per_thread=keep_per_thread)
        purged = await self.purge_soft_deleted(grace_days=7)
        result = {"evicted_expired": expired, "remaining_after_evict": versions, "purged_soft_deleted": purged}
        try:
            from agentportcore.engine.infrastructure.observability.metrics import metrics
            metrics.incr("checkpoint_janitor_evicted_expired", value=expired)
            metrics.incr("checkpoint_janitor_purged_soft", value=purged)
            metrics.gauge("checkpoint_remaining", versions)
        except Exception:
            pass
        return result

    async def start_janitor_loop(
        self, *, ttl_seconds: int, keep_per_thread: int, interval_seconds: int
    ) -> asyncio.Task:
        async def _loop():
            logger.info(f"PgCheckpointBackend janitor started: ttl={ttl_seconds}s, keep={keep_per_thread}/thread, interval={interval_seconds}s")
            while True:
                try:
                    await asyncio.sleep(interval_seconds)
                    result = await self.run_janitor(ttl_seconds=ttl_seconds, keep_per_thread=keep_per_thread)
                    logger.info(f"PgCheckpointBackend janitor: {result}")
                except asyncio.CancelledError:
                    logger.info("PgCheckpointBackend janitor stopped")
                    break
                except Exception as exc:
                    logger.warning(f"PgCheckpointBackend janitor error: {exc}")
        task = asyncio.create_task(_loop())
        return task

    # ---- LangGraph BaseCheckpointSaver 接口 ----

    async def adelete_thread(self, *, thread_id: str) -> int:
        return await self.delete_thread(thread_id=thread_id)

    async def aget_tuple(self, config: Any) -> Any | None:
        thread_id = config.get("configurable", {}).get("thread_id") if isinstance(config, dict) else None
        checkpoint_id = config.get("configurable", {}).get("checkpoint_id") if isinstance(config, dict) else None
        if not thread_id:
            return None
        state = await self.load(thread_id=thread_id, checkpoint_id=checkpoint_id)
        if state is None:
            return None

        pg_meta: dict[str, Any] = {}
        if self._use_pg:
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager

                async with db_manager.session() as session:
                    cid_clause = "WHERE thread_id = :tid"
                    params: dict[str, Any] = {"tid": thread_id}
                    if checkpoint_id:
                        cid_clause = "WHERE checkpoint_id = :cid"
                        params = {"cid": checkpoint_id}
                    result = await session.execute(
                        text(f"SELECT metadata FROM agent_checkpoints {cid_clause} ORDER BY created_at DESC LIMIT 1"),
                        params,
                    )
                    row = result.fetchone()
                    if row and row[0]:
                        pg_meta = row[0] if isinstance(row[0], dict) else json.loads(row[0])
            except Exception:
                pass

        if not pg_meta:
            pg_meta = {"step": 1, "writes": {}, "source": "pg"}

        try:
            from langgraph.checkpoint.base import CheckpointTuple

            return CheckpointTuple(
                config=config,
                checkpoint=state,
                metadata=pg_meta,
                parent_config=None,
                pending_writes=[],
            )
        except ImportError:
            return state

    async def aput(
        self,
        config: Any,
        checkpoint: Any,
        metadata: dict | None = None,
        new_versions: dict | None = None,
    ) -> Any:
        thread_id = config.get("configurable", {}).get("thread_id") if isinstance(config, dict) else None
        state = checkpoint if isinstance(checkpoint, dict) else {"values": checkpoint}

        if thread_id:
            await self.save(
                thread_id=thread_id,
                state=state,
                full=True,
                metadata=metadata,
            )
        return config

    def get_next_version(self, current: Any, channel: Any = None) -> Any:
        import uuid

        return uuid.uuid4().hex[:16]

    async def put(
        self,
        config: Any,
        checkpoint: Any,
        metadata: dict | None = None,
        new_versions: dict | None = None,
    ) -> Any:
        return await self.aput(config, checkpoint, metadata, new_versions)

    def get_tuple(self, config: Any) -> Any | None:
        import asyncio

        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                return None
            return loop.run_until_complete(self.aget_tuple(config))
        except RuntimeError:
            return None

    def get(self, config: Any) -> Any | None:
        ct = self.get_tuple(config)
        return ct.checkpoint if ct else None

    async def aget(self, config: Any) -> Any | None:
        ct = await self.aget_tuple(config)
        return ct.checkpoint if ct else None

    async def alist(
        self,
        config: Any | None = None,
        *,
        limit: int = 10,
        before: Any | None = None,
    ) -> list[Any]:
        return []

    def list(
        self,
        config: Any | None = None,
        *,
        limit: int = 10,
        before: Any | None = None,
    ) -> list[Any]:
        return []

    async def aput_writes(
        self,
        config: Any,
        writes: list[tuple[str, Any]],
        task_id: str = "",
        task_path: str = "",
    ) -> None:
        pass

    def put_writes(
        self,
        config: Any,
        writes: list[tuple[str, Any]],
        task_id: str = "",
        task_path: str = "",
    ) -> None:
        pass

    async def aget_writes(
        self,
        config: Any,
        task_id: str = "",
    ) -> list[Any]:
        return []

    def snapshot(self) -> dict[str, Any]:
        return {
            "use_postgres": self._use_pg,
            "memory_threads": self._memory_store.thread_count(),
            "memory_total_deltas": self._memory_store.total_deltas(),
            "memory_size_bytes": self._memory_store.estimated_size_bytes(),
        }


pg_checkpoint_backend = PgCheckpointBackend()
