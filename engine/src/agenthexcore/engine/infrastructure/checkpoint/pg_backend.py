from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from agenthexcore.engine.infrastructure.checkpoint.delta_checkpoint import (
    DeltaCheckpointStore,
    _hash_state,
)
from loguru import logger


@dataclass
class StoredCheckpoint:
    checkpoint_id: str
    thread_id: str
    parent_id: str | None
    state: dict[str, Any]
    sha256: str
    is_full: bool
    created_at: float = field(default_factory=time.time)


class PgCheckpointBackend:
    """PostgreSQL Checkpoint 持久化后端

    当 PostgreSQL 不可用时自动降级为内存存储（DeltaCheckpointStore）。
    线程安全 + asyncio 友好。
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
                from agenthexcore.engine.infrastructure.postgres.database import db_manager

                await db_manager.get_pool()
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
    ) -> str:
        if checkpoint_id is None:
            checkpoint_id = f"cp_{uuid.uuid4().hex[:16]}"

        if not self._use_pg:
            self._memory_store.save(thread_id, checkpoint_id, state, full=full)
            return checkpoint_id

        try:
            from agenthexcore.engine.infrastructure.postgres.database import db_manager

            sha256 = _hash_state(state)
            full_state = state if full or parent_id is None else None

            async with db_manager.get_connection() as conn:
                await conn.execute(
                    """
                    INSERT INTO agent_checkpoints
                        (checkpoint_id, thread_id, parent_id, full_state, state_sha256, is_full, created_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (checkpoint_id) DO NOTHING
                    """,
                    checkpoint_id,
                    thread_id,
                    parent_id,
                    json.dumps(full_state) if full_state else None,
                    sha256,
                    full,
                    time.time(),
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
            from agenthexcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.get_connection() as conn:
                if checkpoint_id is not None:
                    row = await conn.fetchrow(
                        "SELECT full_state FROM agent_checkpoints WHERE checkpoint_id = $1",
                        checkpoint_id,
                    )
                    if row and row["full_state"]:
                        return json.loads(row["full_state"])

                rows = await conn.fetch(
                    """
                    SELECT checkpoint_id, parent_id, full_state, is_full
                    FROM agent_checkpoints
                    WHERE thread_id = $1
                    ORDER BY created_at ASC
                    """,
                    thread_id,
                )

                if not rows:
                    return None

                chain: list[dict] = [dict(r) for r in rows]

                base_state: dict[str, Any] = {}
                for r in chain:
                    if r["is_full"] and r["full_state"]:
                        base_state = json.loads(r["full_state"])

                if checkpoint_id is not None:
                    target_chain = []
                    for r in chain:
                        target_chain.append(r)
                        if r["checkpoint_id"] == checkpoint_id:
                            break
                    chain = target_chain

                if chain and chain[-1]["is_full"] and chain[-1]["full_state"]:
                    return json.loads(chain[-1]["full_state"])

                state = json.loads(json.dumps(base_state))
                for r in chain:
                    if r["full_state"] and r["is_full"]:
                        state = json.loads(r["full_state"])
                return state
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.load PG error: {exc}, falling back to memory")
            return self._memory_store.load(thread_id, checkpoint_id)

    async def list_checkpoints(self, *, thread_id: str, limit: int = 50) -> list[dict[str, Any]]:
        if not self._use_pg:
            return self._memory_store.list_checkpoints(thread_id, limit)

        try:
            from agenthexcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.get_connection() as conn:
                rows = await conn.fetch(
                    """
                    SELECT checkpoint_id, parent_id, state_sha256, is_full, created_at
                    FROM agent_checkpoints
                    WHERE thread_id = $1
                    ORDER BY created_at DESC
                    LIMIT $2
                    """,
                    thread_id,
                    limit,
                )
                return [dict(r) for r in rows]
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.list_checkpoints PG error: {exc}")
            return self._memory_store.list_checkpoints(thread_id, limit)

    async def delete_thread(self, *, thread_id: str) -> int:
        if not self._use_pg:
            self._memory_store._threads.pop(thread_id, None)
            self._memory_store._bases.pop(thread_id, None)
            return 0

        try:
            from agenthexcore.engine.infrastructure.postgres.database import db_manager

            async with db_manager.get_connection() as conn:
                result = await conn.execute(
                    "DELETE FROM agent_checkpoints WHERE thread_id = $1",
                    thread_id,
                )
                return result or 0
        except Exception as exc:
            logger.warning(f"PgCheckpointBackend.delete_thread PG error: {exc}")
            return 0

    def snapshot(self) -> dict[str, Any]:
        return {
            "use_postgres": self._use_pg,
            "memory_threads": self._memory_store.thread_count(),
            "memory_total_deltas": self._memory_store.total_deltas(),
            "memory_size_bytes": self._memory_store.estimated_size_bytes(),
        }


pg_checkpoint_backend = PgCheckpointBackend()
