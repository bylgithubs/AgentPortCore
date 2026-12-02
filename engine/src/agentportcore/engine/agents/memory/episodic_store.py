from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger


@dataclass
class EpisodicMemoryEntry:
    id: str
    title: str
    content: str
    uid: str = "default"
    agent_slug: str | None = None
    scope: str = "user"
    scene_tags: list[str] = field(default_factory=list)
    context_constraints: dict[str, Any] = field(default_factory=dict)
    outcome: str | None = None
    confidence: float = 0.5
    quality_score: float = 0.5
    source_run_id: str | None = None
    source_thread_id: str | None = None
    occurred_at: str = ""
    is_archived: bool = False

    def __post_init__(self):
        if not self.occurred_at:
            self.occurred_at = datetime.now(UTC).isoformat()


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


class EpisodicMemoryStore:
    """情景记忆：存储完整事件/会话。"""

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def store(
        self,
        *,
        title: str,
        content: str,
        agent_slug: str | None = None,
        scope: str = "user",
        scene_tags: list[str] | None = None,
        context_constraints: dict[str, Any] | None = None,
        outcome: str | None = None,
        confidence: float = 0.5,
        quality_score: float = 0.5,
        source_run_id: str | None = None,
        source_thread_id: str | None = None,
        occurred_at: str | None = None,
    ) -> str:
        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService

        entry_id = uuid.uuid4().hex
        entry = EpisodicMemoryEntry(
            id=entry_id,
            title=title,
            content=content,
            uid=self._uid,
            agent_slug=agent_slug,
            scope=scope,
            scene_tags=scene_tags or [],
            context_constraints=context_constraints or {},
            outcome=outcome,
            confidence=confidence,
            quality_score=quality_score,
            source_run_id=source_run_id,
            source_thread_id=source_thread_id,
            occurred_at=occurred_at or "",
        )

        if _pg_persist_enabled():
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager
                from agentportcore.engine.infrastructure.postgres.models import EpisodicMemoryEntry as PGEntry

                embedding: list[float] | None = None
                try:
                    from agentportcore.engine.application import deps

                    embs = await deps.embeddings.embed([content[:2000]])
                    embedding = [float(v) for v in (embs[0] if embs else [])]
                    if embedding and len(embedding) != _pg_embedding_dim():
                        embedding = None
                except Exception:
                    embedding = None
                try:
                    tsv = await _compute_tsv(f"{title} {content}")
                except Exception:
                    tsv = None

                db = db_manager
                async with db.session(uid=self._uid) as session:
                    pg_entry = PGEntry(
                        id=entry.id,
                        uid=self._uid,
                        agent_slug=entry.agent_slug,
                        scope=entry.scope,
                        title=entry.title,
                        content=entry.content,
                        scene_tags=entry.scene_tags,
                        context_constraints=entry.context_constraints,
                        outcome=entry.outcome,
                        embedding=embedding,
                        content_tsv=tsv,
                        confidence=entry.confidence,
                        quality_score=entry.quality_score,
                        source_run_id=entry.source_run_id,
                        source_thread_id=entry.source_thread_id,
                        occurred_at=datetime.fromisoformat(entry.occurred_at) if entry.occurred_at else None,
                        is_archived=entry.is_archived,
                    )
                    session.add(pg_entry)
                    await session.commit()
            except Exception as exc:
                logger.debug(f"episodic memory persist failed: {exc}")

        await MemoryAuditService(self._uid).log(
            action="create",
            memory_type="episodic",
            memory_id=entry_id,
            new_value=content[:2000],
            source="distiller",
        )
        logger.info(f"episodic memory stored: {entry_id} (title={title})")
        return entry_id

    async def retrieve(self, query: str, top_k: int = 5) -> list[EpisodicMemoryEntry]:
        from agentportcore.engine.agents.memory.retrieval import HybridRetriever

        retriever = HybridRetriever(self._uid)
        results = await retriever.retrieve(query, memory_types=["episodic"], top_k=top_k)

        retrieved: list[EpisodicMemoryEntry] = []
        for r in results:
            retrieved.append(
                EpisodicMemoryEntry(
                    id=r.id,
                    title="",
                    content=r.content,
                    uid=self._uid,
                )
            )
        return retrieved

    async def get_by_thread(self, source_thread_id: str) -> list[EpisodicMemoryEntry]:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import EpisodicMemoryEntry as PGEntry
            from sqlalchemy import select

            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    select(PGEntry)
                    .where(
                        PGEntry.source_thread_id == source_thread_id,
                        PGEntry.uid == self._uid,
                    )
                    .order_by(PGEntry.occurred_at.desc())
                )
                return [
                    EpisodicMemoryEntry(
                        id=row.id,
                        title=row.title,
                        content=row.content,
                        uid=row.uid,
                        agent_slug=row.agent_slug,
                        scope=row.scope or "user",
                        scene_tags=list(row.scene_tags or []),
                        context_constraints=dict(row.context_constraints or {}),
                        outcome=row.outcome,
                        confidence=float(row.confidence or 0.5),
                        quality_score=float(row.quality_score or 0.5),
                        source_run_id=row.source_run_id,
                        source_thread_id=row.source_thread_id,
                        occurred_at=row.occurred_at.isoformat() if row.occurred_at else "",
                        is_archived=bool(row.is_archived),
                    )
                    for row in result.scalars().all()
                ]
        except Exception as exc:
            logger.debug(f"get episodic by thread failed: {exc}")
            return []
