from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger


@dataclass
class ProceduralMemoryEntry:
    id: str
    name: str
    description: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    success_count: int = 0
    avg_quality: float = 0.0
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    last_used_at: str = ""

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now(UTC).isoformat()


class ProceduralMemoryStore:
    async def store(
        self,
        name: str,
        description: str,
        steps: list[dict[str, Any]],
        tools_used: list[str] | None = None,
        success: bool = True,
        quality_score: float = 0.5,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        entry_id = uuid.uuid4().hex
        existing = next((e for e in self._entries.values() if e.name == name), None)
        if existing:
            existing.success_count += 1 if success else 0
            total = existing.success_count
            existing.avg_quality = (existing.avg_quality * (total - 1) + quality_score) / total
            existing.last_used_at = datetime.now(UTC).isoformat()
            return existing.id

        entry = ProceduralMemoryEntry(
            id=entry_id,
            name=name,
            description=description,
            steps=steps,
            tools_used=tools_used or [],
            success_count=1 if success else 0,
            avg_quality=quality_score,
            extra_metadata=extra_metadata or {},
        )
        self._entries[entry_id] = entry
        logger.info(f"procedural memory stored: {name} (quality={quality_score:.2f})")
        return entry_id

    async def retrieve(self, query: str, top_k: int = 3, min_success_rate: float = 0.3) -> list[ProceduralMemoryEntry]:
        if not self._entries:
            return []
        results = sorted(
            [e for e in self._entries.values() if e.success_count > 0 and e.avg_quality >= min_success_rate],
            key=lambda e: e.success_count * e.avg_quality,
            reverse=True,
        )
        return results[:top_k]

    async def distill_from_dag(self, dag_plan: dict[str, Any], run_id: str, quality_score: float = 0.5) -> str | None:
        nodes = dag_plan.get("nodes", [])
        if not nodes:
            return None
        name = f"dag_{run_id[:8]}"
        description = f"DAG plan from run {run_id}"
        tools_used: list[str] = []
        steps = []
        for node in nodes:
            steps.append(
                {
                    "node_id": node.get("node_id", ""),
                    "agent_slug": node.get("agent_slug", ""),
                    "description": node.get("description", ""),
                }
            )
        entry_id = await self.store(
            name=name,
            description=description,
            steps=steps,
            tools_used=tools_used,
            quality_score=quality_score,
            extra_metadata={"source_run": run_id},
        )
        return entry_id

    def get_all(self) -> list[ProceduralMemoryEntry]:
        return list(self._entries.values())

    def delete(self, entry_id: str) -> bool:
        return self._entries.pop(entry_id, None) is not None


procedural_store = ProceduralMemoryStore()
