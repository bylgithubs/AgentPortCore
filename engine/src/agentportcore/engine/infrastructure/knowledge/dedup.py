from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.chunker import TextChunk


@dataclass
class DedupResult:
    total_input: int
    exact_removed: int
    semantic_removed: int
    kept: int


def _content_hash(text: str) -> str:
    normalized = " ".join(text.strip().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def exact_dedupe_chunks(chunks: list["TextChunk"]) -> tuple[list["TextChunk"], int]:
    seen_hashes: set[str] = set()
    kept: list[TextChunk] = []
    removed = 0

    for chunk in chunks:
        h = _content_hash(chunk.content)
        if h in seen_hashes:
            removed += 1
            continue
        seen_hashes.add(h)
        kept.append(chunk)

    return kept, removed


async def semantic_dedupe_against_kb(
    chunks: list["TextChunk"],
    *,
    kb_id: str,
    uid: str,
    threshold: float = 0.92,
    max_compare_chunks: int = 200,
) -> tuple[list["TextChunk"], int]:
    if not chunks or threshold >= 1.0:
        return chunks, 0

    try:
        from agentportcore.engine.infrastructure.embeddings.service import get_embeddings
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel
        from sqlalchemy import select

        texts = [c.content for c in chunks]
        new_embeddings = await get_embeddings(texts)
        if not new_embeddings or all(e is None for e in new_embeddings):
            return chunks, 0

        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(
                select(ChunkModel.content, ChunkModel.embedding)
                .where(
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                    ChunkModel.is_deleted.is_(False),
                    ChunkModel.embedding.isnot(None),
                )
                .limit(max_compare_chunks)
            )
            existing_rows = result.all()

        if not existing_rows:
            return chunks, 0

        kept_indices: list[int] = []
        removed = 0

        for i, new_emb in enumerate(new_embeddings):
            if new_emb is None:
                kept_indices.append(i)
                continue

            is_dup = False
            for _existing_content, existing_emb in existing_rows:
                if existing_emb is None:
                    continue
                sim = _cosine_similarity(new_emb, existing_emb)
                if sim >= threshold:
                    is_dup = True
                    break

            if is_dup:
                removed += 1
            else:
                kept_indices.append(i)

        kept_chunks = [chunks[i] for i in kept_indices]
        if removed > 0:
            logger.info(
                f"semantic dedup: removed {removed}/{len(chunks)} chunks "
                f"from kb {kb_id} (threshold={threshold})"
            )
        return kept_chunks, removed

    except Exception as exc:
        logger.debug(f"semantic dedup skipped: {exc}")
        return chunks, 0


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    import math

    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=False):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


async def dedup_pipeline(
    chunks: list["TextChunk"],
    *,
    kb_id: str | None = None,
    uid: str | None = None,
    semantic_threshold: float = 0.92,
    enable_semantic: bool = True,
) -> DedupResult:
    total_input = len(chunks)

    kept, exact_removed = exact_dedupe_chunks(chunks)

    semantic_removed = 0
    if enable_semantic and kb_id and uid and kept:
        kept, semantic_removed = await semantic_dedupe_against_kb(
            kept,
            kb_id=kb_id,
            uid=uid,
            threshold=semantic_threshold,
        )

    return DedupResult(
        total_input=total_input,
        exact_removed=exact_removed,
        semantic_removed=semantic_removed,
        kept=len(kept),
    )