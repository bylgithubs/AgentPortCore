from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger


@dataclass
class SemanticMemoryEntry:
    id: str
    content: str
    source: str = "auto_distilled"
    confidence: float = 0.6
    quality_score: float = 0.5
    scope: str = "user"
    agent_slug: str | None = None
    name: str | None = None
    entity: str | None = None
    is_core: bool = False
    core_priority: int = 0
    valid_from: str | None = None
    valid_to: str | None = None
    tags: list[str] = field(default_factory=list)
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    access_count: int = 0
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
    """在 Python 侧生成 tsvector 字符串，由 DB 存储。"""
    if not content:
        return None
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from sqlalchemy import text

        db = db_manager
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
    entry: SemanticMemoryEntry, embedding: list[float] | None, tsv: str | None, uid: str | None
) -> None:
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentMemoryEntry

        db = db_manager
        async with db.session(uid=uid) as session:
            pg_entry = AgentMemoryEntry(
                id=entry.id,
                uid=uid or "default",
                name=entry.name or entry.content[:256],
                value=entry.content,
                source=entry.source,
                kind="semantic",
                scope=entry.scope,
                agent_slug=entry.agent_slug,
                entity=entry.entity,
                confidence=entry.confidence,
                quality_score=entry.quality_score,
                is_core=entry.is_core,
                core_priority=entry.core_priority,
                valid_from=datetime.fromisoformat(entry.valid_from) if entry.valid_from else None,
                valid_to=datetime.fromisoformat(entry.valid_to) if entry.valid_to else None,
                tags=entry.tags,
                extra_metadata=entry.extra_metadata,
                embedding=embedding,
                content_tsv=tsv,
                access_count=entry.access_count,
                created_at=datetime.fromisoformat(entry.created_at) if entry.created_at else None,
            )
            await session.merge(pg_entry)
            await session.commit()
    except Exception as exc:
        logger.debug(f"semantic memory persist to pg failed: {exc}")


async def _seed_from_pg(store: "SemanticMemoryStore", uid: str | None) -> int:
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentMemoryEntry
        from sqlalchemy import select

        db = db_manager
        count = 0
        async with db.read_session(uid=uid) as session:
            result = await session.execute(
                select(AgentMemoryEntry).where(
                    AgentMemoryEntry.kind == "semantic",
                    AgentMemoryEntry.uid == (uid or "default"),
                )
            )
            for row in result.scalars().all():
                if row.id in store._entries:
                    continue
                store._entries[row.id] = SemanticMemoryEntry(
                    id=row.id,
                    content=row.value,
                    source=row.source,
                    confidence=float(row.confidence or 0.6),
                    quality_score=float(row.quality_score or 0.5),
                    scope=row.scope or "user",
                    agent_slug=row.agent_slug,
                    name=row.name,
                    entity=row.entity,
                    is_core=bool(row.is_core),
                    core_priority=int(row.core_priority or 0),
                    valid_from=row.valid_from.isoformat() if row.valid_from else None,
                    valid_to=row.valid_to.isoformat() if row.valid_to else None,
                    tags=list(row.tags or []),
                    extra_metadata=dict(row.extra_metadata or {}),
                    access_count=int(row.access_count or 0),
                    created_at=row.created_at.isoformat() if row.created_at else "",
                )
                count += 1
        logger.info(f"seeded {count} semantic memory entries from postgres")
        return count
    except Exception as exc:
        logger.debug(f"semantic memory seed from pg failed: {exc}")
        return 0


class SemanticMemoryStore:
    def __init__(self, *, uid: str | None = None, seed: bool | None = None) -> None:
        self._entries: dict[str, SemanticMemoryEntry] = {}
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
        source: str = "auto_distilled",
        confidence: float = 0.6,
        quality_score: float = 0.5,
        scope: str = "user",
        agent_slug: str | None = None,
        name: str | None = None,
        entity: str | None = None,
        is_core: bool = False,
        core_priority: int = 0,
        valid_from: str | None = None,
        valid_to: str | None = None,
        tags: list[str] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService
        from agentportcore.engine.agents.memory.dedup_service import MemoryDedupService
        from agentportcore.engine.agents.memory.poisoning_guard import check_poisoning_risk

        risk = check_poisoning_risk(content)
        if risk.risk_level != "safe":
            confidence = min(confidence, 0.2)
            extra_metadata = (extra_metadata or {}) | {
                "poisoning_risk": risk.risk_level,
                "risk_markers": risk.markers,
            }

        is_dup, dup_id = await MemoryDedupService(self._uid).is_duplicate(content, memory_type="semantic")
        if is_dup and dup_id:
            existing = self._entries.get(dup_id)
            if existing:
                existing.confidence = max(existing.confidence, confidence)
                existing.quality_score = max(existing.quality_score, quality_score)
                if _pg_persist_enabled():
                    asyncio.create_task(self._refresh_existing(existing))
                await MemoryAuditService(self._uid).log(
                    operation="deduplicate",
                    memory_type="semantic",
                    memory_id=dup_id,
                    content_snapshot=content,
                )
                return dup_id

        entry_id = uuid.uuid4().hex
        entry = SemanticMemoryEntry(
            id=entry_id,
            content=content,
            source=source,
            confidence=confidence,
            quality_score=quality_score,
            scope=scope,
            agent_slug=agent_slug,
            name=name,
            entity=entity,
            is_core=is_core,
            core_priority=core_priority,
            valid_from=valid_from,
            valid_to=valid_to,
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
            try:
                tsv = await _compute_tsv(content)
            except Exception:
                tsv = None
            try:
                asyncio.create_task(_persist_to_pg(entry, embedding, tsv, self._uid))
            except Exception:
                pass

        await MemoryAuditService(self._uid).log(
            operation="create",
            memory_type="semantic",
            memory_id=entry_id,
            content_snapshot=content,
        )
        logger.info(f"semantic memory stored: {entry_id} (confidence={confidence:.2f} risk={risk.risk_level})")
        return entry_id

    async def _refresh_existing(self, entry: SemanticMemoryEntry) -> None:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import AgentMemoryEntry
            from sqlalchemy import select

            db = db_manager
            async with db.session(uid=self._uid) as session:
                result = await session.execute(
                    select(AgentMemoryEntry).where(
                        AgentMemoryEntry.id == entry.id,
                        AgentMemoryEntry.uid == (self._uid or "default"),
                    )
                )
                pg = result.scalars().first()
                if pg:
                    pg.confidence = entry.confidence
                    pg.quality_score = entry.quality_score
                    await session.commit()
        except Exception as exc:
            logger.debug(f"refresh existing semantic failed: {exc}")

    async def retrieve(self, query: str, top_k: int = 5, min_confidence: float = 0.2) -> list[SemanticMemoryEntry]:
        from agentportcore.engine.agents.memory.retrieval import HybridRetriever

        retriever = HybridRetriever(self._uid)
        results = await retriever.retrieve(query, memory_types=["semantic"], top_k=top_k)

        retrieved: list[SemanticMemoryEntry] = []
        for r in results:
            entry = self._entries.get(r.id)
            if not entry:
                entry = SemanticMemoryEntry(id=r.id, content=r.content)
                self._entries[r.id] = entry
            if entry.confidence < min_confidence:
                continue
            entry.access_count += 1
            retrieved.append(entry)
        return retrieved

    async def get_core_memory(self, agent_slug: str | None = None) -> list[SemanticMemoryEntry]:
        """获取 Core Memory（is_core=True），按 priority 降序。

        优先从 PG 读取（确保跨实例一致），同时合并内存中已有的 core 条目。
        """
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentMemoryEntry
        from sqlalchemy import select

        core: dict[str, SemanticMemoryEntry] = {}

        for e in self._entries.values():
            if e.is_core:
                if agent_slug and e.agent_slug not in (None, agent_slug):
                    continue
                core[e.id] = e

        if _pg_persist_enabled():
            try:
                db = db_manager
                async with db.read_session(uid=self._uid) as session:
                    stmt = select(AgentMemoryEntry).where(AgentMemoryEntry.is_core.is_(True))
                    if agent_slug:
                        stmt = stmt.where(
                            (AgentMemoryEntry.agent_slug.is_(None))
                            | (AgentMemoryEntry.agent_slug == agent_slug)
                        )
                    stmt = stmt.order_by(AgentMemoryEntry.core_priority.desc())
                    result = await session.execute(stmt)
                    for r in result.scalars().all():
                        if r.id not in core:
                            entry = SemanticMemoryEntry(
                                id=r.id,
                                content=r.value,
                                source=r.source,
                                scope=r.scope,
                                confidence=r.confidence or 0.0,
                                is_core=True,
                                core_priority=r.core_priority or 0,
                                agent_slug=r.agent_slug,
                                tags=list(r.tags) if r.tags else [],
                                quality_score=r.quality_score or 0.0,
                            )
                            core[r.id] = entry
                            self._entries[r.id] = entry
            except Exception as exc:
                logger.debug(f"get_core_memory pg query failed: {exc}")

        sorted_core = sorted(core.values(), key=lambda e: e.core_priority, reverse=True)
        return sorted_core

    async def promote_to_core(self, entry_id: str, priority: int = 0) -> bool:
        entry = self._entries.get(entry_id)
        if entry is None:
            return False
        entry.is_core = True
        entry.core_priority = priority

        if _pg_persist_enabled():
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager
                from sqlalchemy import text

                db = db_manager
                async with db.session(uid=self._uid) as session:
                    await session.execute(
                        text(
                            "UPDATE agent_memory_entries SET is_core = TRUE, core_priority = :p WHERE id = :id"
                        ),
                        {"p": priority, "id": entry_id},
                    )
                    await session.commit()
            except Exception as exc:
                logger.debug(f"promote_to_core pg failed: {exc}")

        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService

        await MemoryAuditService(self._uid).log(
            operation="promote_core", memory_type="semantic", memory_id=entry_id
        )
        return True

    async def demote_from_core(self, entry_id: str) -> bool:
        entry = self._entries.get(entry_id)
        if entry is None:
            return False
        entry.is_core = False

        if _pg_persist_enabled():
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager
                from sqlalchemy import text

                db = db_manager
                async with db.session(uid=self._uid) as session:
                    await session.execute(
                        text("UPDATE agent_memory_entries SET is_core = FALSE WHERE id = :id"),
                        {"id": entry_id},
                    )
                    await session.commit()
            except Exception as exc:
                logger.debug(f"demote_from_core pg failed: {exc}")

        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService

        await MemoryAuditService(self._uid).log(
            operation="demote_core", memory_type="semantic", memory_id=entry_id
        )
        return True

    async def set_core_memory(self, content: str, *, priority: int = 0, source: str = "core") -> str:
        entry_id = await self.store(content=content, source=source, is_core=True, core_priority=priority)
        return entry_id

    def get_all(self) -> list[SemanticMemoryEntry]:
        return list(self._entries.values())

    def delete(self, entry_id: str) -> bool:
        return self._entries.pop(entry_id, None) is not None

    async def distill_from_run(self, execution_history: list[dict], run_id: str) -> list[str]:
        distilled_ids: list[str] = []
        summaries: list[str] = []

        for event in execution_history:
            result = event.get("result", "")
            if isinstance(result, str) and len(result) > 50:
                summaries.append(result[:500])

        unique_summaries = list(set(summaries))[:3]
        for summary in unique_summaries:
            mid = await self.store(
                content=summary,
                source="auto_distilled",
                confidence=0.6,
                extra_metadata={"source_run": run_id},
            )
            distilled_ids.append(mid)

        logger.info(f"distilled {len(distilled_ids)} semantic memories from run {run_id}")
        return distilled_ids


semantic_store = SemanticMemoryStore()