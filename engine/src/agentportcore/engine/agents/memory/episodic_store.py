from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger


@dataclass
class EpisodicMemoryEntry:
    id: str
    conversation_thread_id: str
    title: str
    summary: str
    uid: str = "default"
    agent_slug: str | None = None
    run_id: str | None = None
    key_insights: list[str] = field(default_factory=list)
    participants: list[str] = field(default_factory=list)
    outcome: str | None = None
    tags: list[str] = field(default_factory=list)
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    happened_at: str = ""

    def __post_init__(self):
        if not self.happened_at:
            self.happened_at = datetime.now(UTC).isoformat()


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


class EpisodicMemoryStore:
    """情景记忆：存储完整事件/会话的摘要。"""

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"

    async def store(
        self,
        *,
        conversation_thread_id: str,
        title: str,
        summary: str,
        agent_slug: str | None = None,
        run_id: str | None = None,
        key_insights: list[str] | None = None,
        participants: list[str] | None = None,
        outcome: str | None = None,
        tags: list[str] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService

        entry_id = uuid.uuid4().hex
        entry = EpisodicMemoryEntry(
            id=entry_id,
            conversation_thread_id=conversation_thread_id,
            title=title,
            summary=summary,
            uid=self._uid,
            agent_slug=agent_slug,
            run_id=run_id,
            key_insights=key_insights or [],
            participants=participants or [],
            outcome=outcome,
            tags=tags or [],
            extra_metadata=extra_metadata or {},
        )

        if _pg_persist_enabled():
            try:
                from agentportcore.engine.infrastructure.postgres.database import get_database
                from agentportcore.engine.infrastructure.postgres.models import EpisodicMemoryEntry as PGEntry

                embedding: list[float] | None = None
                try:
                    from agentportcore.engine.application.deps import embeddings

                    embs = await embeddings.embed([summary[:2000]])
                    embedding = [float(v) for v in (embs[0] if embs else [])]
                    if embedding and len(embedding) != _pg_embedding_dim():
                        embedding = None
                except Exception:
                    embedding = None
                tsv = await _compute_tsv(f"{title} {summary}")

                db = get_database()
                async with db.session(uid=self._uid) as session:
                    pg_entry = PGEntry(
                        id=entry.id,
                        conversation_thread_id=entry.conversation_thread_id,
                        uid=self._uid,
                        agent_slug=entry.agent_slug,
                        run_id=entry.run_id,
                        title=entry.title,
                        summary=entry.summary,
                        key_insights=entry.key_insights,
                        participants=entry.participants,
                        outcome=entry.outcome,
                        embedding=embedding,
                        content_tsv=tsv,
                        tags=entry.tags,
                        extra_metadata=entry.extra_metadata,
                        happened_at=datetime.fromisoformat(entry.happened_at),
                    )
                    session.add(pg_entry)
                    await session.commit()
            except Exception as exc:
                logger.debug(f"episodic memory persist failed: {exc}")

        await MemoryAuditService(self._uid).log(
            operation="create",
            memory_type="episodic",
            memory_id=entry_id,
            content_snapshot=summary,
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
                    conversation_thread_id="",
                    title="",
                    summary=r.content,
                    uid=self._uid,
                )
            )
        return retrieved

    async def get_by_thread(self, conversation_thread_id: str) -> list[EpisodicMemoryEntry]:
        try:
            from agentportcore.engine.infrastructure.postgres.database import get_database
            from agentportcore.engine.infrastructure.postgres.models import EpisodicMemoryEntry as PGEntry
            from sqlalchemy import select

            db = get_database()
            async with db.read_session(uid=self._uid) as session:
                result = await session.execute(
                    select(PGEntry)
                    .where(PGEntry.conversation_thread_id == conversation_thread_id)
                    .order_by(PGEntry.happened_at.desc())
                )
                return [
                    EpisodicMemoryEntry(
                        id=row.id,
                        conversation_thread_id=row.conversation_thread_id,
                        title=row.title,
                        summary=row.summary,
                        uid=row.uid,
                        agent_slug=row.agent_slug,
                        run_id=row.run_id,
                        key_insights=list(row.key_insights or []),
                        participants=list(row.participants or []),
                        outcome=row.outcome,
                        tags=list(row.tags or []),
                        extra_metadata=dict(row.extra_metadata or {}),
                        happened_at=row.happened_at.isoformat() if row.happened_at else "",
                    )
                    for row in result.scalars().all()
                ]
        except Exception as exc:
            logger.debug(f"get episodic by thread failed: {exc}")
            return []