from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger


@dataclass
class ProceduralMemoryEntry:
    id: str
    content: str
    trigger: str | None = None
    scope: str = "user"
    quality_score: float = 0.5
    access_count: int = 0
    tags: list[str] = field(default_factory=list)
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now(UTC).isoformat()


def _pg_persist_enabled() -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings

        return bool(getattr(get_settings(), "memory_pg_persist", False))
    except Exception:
        return False


def _pg_embedding_dim() -> int:
    try:
        from agentportcore.engine.config.settings import get_settings

        return int(getattr(get_settings(), "memory_pg_embedding_dim", 1024))
    except Exception:
        return 1024


async def _compute_tsv(content: str) -> str | None:
    if not content:
        return None
    try:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from sqlalchemy import text

        db = get_database()
        async with db.read_session() as session:
            result = await session.execute(
                text("SELECT to_tsvector('simple', :c) AS tsv"), {"c": content[:2000]}
            )
            row = result.mappings().first()
            return str(row["tsv"]) if row and row["tsv"] else None
    except Exception as exc:
        logger.debug(f"tsv compute failed: {exc}")
        return None


async def _persist_to_pg(
    entry: ProceduralMemoryEntry, embedding: list[float] | None, tsv: str | None, uid: str | None
) -> None:
    try:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry

        db = get_database()
        async with db.session(uid=uid) as session:
            pg_entry = AgentProceduralEntry(
                id=entry.id,
                uid=uid or "default",
                content=entry.content,
                trigger=entry.trigger,
                scope=entry.scope,
                quality_score=entry.quality_score,
                tags=entry.tags,
                extra_metadata=entry.extra_metadata,
                embedding=embedding,
                content_tsv=tsv,
                access_count=entry.access_count,
                created_at=datetime.fromisoformat(entry.created_at) if entry.created_at else None,
            )
            session.merge(pg_entry)
            await session.commit()
    except Exception as exc:
        logger.debug(f"procedural memory persist to pg failed: {exc}")


async def _seed_from_pg(store: "ProceduralMemoryStore", uid: str | None) -> int:
    try:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry
        from sqlalchemy import select

        db = get_database()
        count = 0
        async with db.read_session(uid=uid) as session:
            result = await session.execute(select(AgentProceduralEntry))
            for row in result.scalars().all():
                if row.id in store._entries:
                    continue
                store._entries[row.id] = ProceduralMemoryEntry(
                    id=row.id,
                    content=row.content,
                    trigger=row.trigger,
                    scope=row.scope or "user",
                    quality_score=float(row.quality_score or 0.5),
                    access_count=int(row.access_count or 0),
                    tags=list(row.tags or []),
                    extra_metadata=dict(row.extra_metadata or {}),
                    created_at=row.created_at.isoformat() if row.created_at else "",
                )
                count += 1
        logger.info(f"seeded {count} procedural memory entries from postgres")
        return count
    except Exception as exc:
        logger.debug(f"procedural memory seed from pg failed: {exc}")
        return 0


class ProceduralMemoryStore:
    def __init__(self, *, uid: str | None = None, seed: bool | None = None) -> None:
        self._entries: dict[str, ProceduralMemoryEntry] = {}
        self._uid = uid or "default"
        if seed is None:
            try:
                from agentportcore.engine.config.settings import get_settings

                seed = bool(getattr(get_settings(), "memory_pg_seed_on_startup", True)) and _pg_persist_enabled()
            except Exception:
                seed = False
        if seed and _pg_persist_enabled():
            try:
                asyncio.create_task(_seed_from_pg(self, self._uid))
            except Exception:
                pass

    async def store(
        self,
        content: str,
        trigger: str | None = None,
        scope: str = "user",
        quality_score: float = 0.5,
        tags: list[str] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService
        from agentportcore.engine.agents.memory.dedup_service import MemoryDedupService

        is_dup, dup_id = await MemoryDedupService(self._uid).is_duplicate(content, memory_type="procedural")
        if is_dup and dup_id:
            existing = self._entries.get(dup_id)
            if existing:
                existing.quality_score = max(existing.quality_score, quality_score)
                return dup_id

        entry_id = uuid.uuid4().hex
        entry = ProceduralMemoryEntry(
            id=entry_id,
            content=content,
            trigger=trigger,
            scope=scope,
            quality_score=quality_score,
            tags=tags or [],
            extra_metadata=extra_metadata or {},
        )
        self._entries[entry_id] = entry

        embedding: list[float] | None = None
        tsv: str | None = None
        if _pg_persist_enabled():
            try:
                from agentportcore.engine.application.deps import embeddings

                embs = await embeddings.embed([content[:2000]])
                embedding = [float(v) for v in (embs[0] if embs else [])]
                if embedding and len(embedding) != _pg_embedding_dim():
                    embedding = None
            except Exception:
                embedding = None
            tsv = await _compute_tsv(content)
            try:
                asyncio.create_task(_persist_to_pg(entry, embedding, tsv, self._uid))
            except Exception:
                pass

        await MemoryAuditService(self._uid).log(
            operation="create",
            memory_type="procedural",
            memory_id=entry_id,
            content_snapshot=content,
        )
        logger.info(f"procedural memory stored: {entry_id} (quality={quality_score:.2f})")
        return entry_id

    async def store_sequence(
        self,
        *,
        agent_id: str,
        trigger: str,
        steps: list[str],
        success: bool = True,
    ) -> str:
        """将工具调用序列存储为过程记忆。"""
        content = f"[{agent_id}] Trigger: {trigger}\nSteps:\n" + "\n".join(
            f"- {s}" for s in steps
        )
        return await self.store(
            content=content,
            trigger=trigger,
            quality_score=1.0 if success else 0.3,
            tags=["sequence", agent_id],
            extra_metadata={"agent_id": agent_id, "steps": steps, "success": success},
        )

    async def retrieve(self, query: str, top_k: int = 3) -> list[ProceduralMemoryEntry]:
        from agentportcore.engine.agents.memory.retrieval import HybridRetriever

        retriever = HybridRetriever(self._uid)
        results = await retriever.retrieve(query, memory_types=["procedural"], top_k=top_k)

        retrieved: list[ProceduralMemoryEntry] = []
        for r in results:
            entry = self._entries.get(r.id)
            if not entry:
                entry = ProceduralMemoryEntry(id=r.id, content=r.content)
                self._entries[r.id] = entry
            entry.access_count += 1
            retrieved.append(entry)
        return retrieved

    def get_all(self) -> list[ProceduralMemoryEntry]:
        return list(self._entries.values())

    def delete(self, entry_id: str) -> bool:
        return self._entries.pop(entry_id, None) is not None


procedural_store = ProceduralMemoryStore()