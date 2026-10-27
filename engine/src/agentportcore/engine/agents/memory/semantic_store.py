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
    source: str
    confidence: float = 0.5
    tags: list[str] = field(default_factory=list)
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    accessed_at: str = ""
    access_count: int = 0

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

        return int(getattr(get_settings(), "memory_pg_embedding_dim", 384))
    except Exception:
        return 384


async def _persist_to_pg(entry: SemanticMemoryEntry, embedding: list[float] | None, uid: str | None) -> None:
    try:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from agentportcore.engine.infrastructure.postgres.models import AgentMemoryEntry

        db = get_database()
        async with db.session(uid=uid) as session:
            pg_entry = AgentMemoryEntry(
                id=entry.id,
                uid=uid or "default",
                content=entry.content,
                source=entry.source,
                kind="semantic",
                confidence=entry.confidence,
                tags=entry.tags,
                extra_metadata=entry.extra_metadata,
                embedding=embedding,
                access_count=entry.access_count,
                accessed_at=datetime.fromisoformat(entry.accessed_at) if entry.accessed_at else None,
                created_at=datetime.fromisoformat(entry.created_at) if entry.created_at else None,
            )
            session.merge(pg_entry)
            await session.commit()
    except Exception as exc:
        logger.debug(f"semantic memory persist to pg failed: {exc}")


async def _seed_from_pg(store: SemanticMemoryStore, uid: str | None) -> int:
    try:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from agentportcore.engine.infrastructure.postgres.models import AgentMemoryEntry
        from sqlalchemy import select

        db = get_database()
        count = 0
        async with db.read_session(uid=uid) as session:
            result = await session.execute(
                select(AgentMemoryEntry).where(AgentMemoryEntry.kind == "semantic")
            )
            for row in result.scalars().all():
                if row.id in store._entries:
                    continue
                created = row.created_at.isoformat() if row.created_at else ""
                accessed = row.accessed_at.isoformat() if row.accessed_at else ""
                store._entries[row.id] = SemanticMemoryEntry(
                    id=row.id,
                    content=row.content,
                    source=row.source,
                    confidence=float(row.confidence or 0.5),
                    tags=list(row.tags or []),
                    extra_metadata=dict(row.extra_metadata or {}),
                    created_at=created,
                    accessed_at=accessed,
                    access_count=int(row.access_count or 0),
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
        confidence: float = 0.5,
        tags: list[str] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        entry_id = uuid.uuid4().hex
        from agentportcore.engine.agents.memory.poisoning_guard import check_poisoning_risk

        risk = check_poisoning_risk(content)
        if risk.risk_level != "safe":
            confidence = min(confidence, 0.2)
            extra_metadata = (extra_metadata or {}) | {
                "poisoning_risk": risk.risk_level,
                "risk_markers": risk.markers,
            }

        entry = SemanticMemoryEntry(
            id=entry_id,
            content=content,
            source=source,
            confidence=confidence,
            tags=tags or [],
            extra_metadata=extra_metadata or {},
        )
        self._entries[entry_id] = entry

        _embedding: list[float] | None = None
        if _pg_persist_enabled():
            try:
                from agentportcore.engine.application.deps import embeddings

                embs = await embeddings.embed([content[:2000]])
                _embedding = [float(v) for v in (embs[0] if embs else [])]
                if _embedding and len(_embedding) != _pg_embedding_dim():
                    _embedding = None
            except Exception:
                _embedding = None
            try:
                asyncio.create_task(_persist_to_pg(entry, _embedding, self._uid))
            except Exception:
                pass

        logger.info(f"semantic memory stored: {entry_id} (confidence={confidence:.2f} risk={risk.risk_level})")
        return entry_id

    async def retrieve(self, query: str, top_k: int = 5, min_confidence: float = 0.2) -> list[SemanticMemoryEntry]:
        if not self._entries:
            return []

        from agentportcore.engine.application.deps import embeddings

        try:
            query_emb = await embeddings.embed([query])
        except Exception:
            return [e for e in self._entries.values() if e.confidence >= min_confidence][:top_k]

        scored: list[tuple[float, SemanticMemoryEntry]] = []
        for entry in self._entries.values():
            if entry.confidence < min_confidence:
                continue
            try:
                entry_emb = await embeddings.embed([entry.content])
                similarity = _cosine_similarity(query_emb[0], entry_emb[0])
                scored.append((similarity * entry.confidence, entry))
            except Exception:
                continue

        scored.sort(key=lambda x: x[0], reverse=True)
        for _, entry in scored[:top_k]:
            entry.access_count += 1
            entry.accessed_at = datetime.now(UTC).isoformat()

        return [entry for _, entry in scored[:top_k]]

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


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


semantic_store = SemanticMemoryStore()
