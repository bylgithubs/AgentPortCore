from __future__ import annotations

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


class SemanticMemoryStore:
    def __init__(self) -> None:
        self._entries: dict[str, SemanticMemoryEntry] = {}

    async def store(
        self,
        content: str,
        source: str = "auto_distilled",
        confidence: float = 0.5,
        tags: list[str] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        entry_id = uuid.uuid4().hex
        from agenthexcore.engine.agents.memory.poisoning_guard import check_poisoning_risk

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
        logger.info(f"semantic memory stored: {entry_id} (confidence={confidence:.2f} risk={risk.risk_level})")
        return entry_id

    async def retrieve(self, query: str, top_k: int = 5, min_confidence: float = 0.2) -> list[SemanticMemoryEntry]:
        if not self._entries:
            return []

        from agenthexcore.engine.application.deps import embeddings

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
