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


def _pg_persist_enabled() -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings

        return bool(getattr(get_settings(), "memory_pg_persist", False))
    except Exception:
        return False


async def _persist_to_pg(entry: ProceduralMemoryEntry, uid: str | None) -> None:
    try:
        from agentportcore.engine.infrastructure.postgres.database import get_database
        from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry

        db = get_database()
        async with db.session(uid=uid) as session:
            pg_entry = AgentProceduralEntry(
                id=entry.id,
                uid=uid or "default",
                name=entry.name,
                description=entry.description,
                dag_plan={
                    "steps": entry.steps,
                    "tools_used": entry.tools_used,
                },
                success_rate=float(entry.success_count),
                usage_count=int(entry.success_count),
                quality_score=float(entry.avg_quality),
                extra_metadata=entry.extra_metadata,
                last_used_at=datetime.fromisoformat(entry.last_used_at) if entry.last_used_at else None,
                created_at=datetime.fromisoformat(entry.created_at) if entry.created_at else None,
            )
            session.merge(pg_entry)
            await session.commit()
    except Exception as exc:
        logger.debug(f"procedural memory persist to pg failed: {exc}")


async def _seed_from_pg(store: ProceduralMemoryStore, uid: str | None) -> int:
    try:
        from sqlalchemy import select

        from agentportcore.engine.infrastructure.postgres.database import get_database
        from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry

        db = get_database()
        count = 0
        async with db.read_session(uid=uid) as session:
            result = await session.execute(select(AgentProceduralEntry))
            for row in result.scalars().all():
                if row.id in store._entries:
                    continue
                dag = dict(row.dag_plan or {})
                created = row.created_at.isoformat() if row.created_at else ""
                last_used = row.last_used_at.isoformat() if row.last_used_at else ""
                store._entries[row.id] = ProceduralMemoryEntry(
                    id=row.id,
                    name=row.name,
                    description=row.description or "",
                    steps=list(dag.get("steps", [])),
                    tools_used=list(dag.get("tools_used", [])),
                    success_count=int(row.usage_count or 0),
                    avg_quality=float(row.quality_score or 0.0),
                    extra_metadata=dict(row.extra_metadata or {}),
                    created_at=created,
                    last_used_at=last_used,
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
            if _pg_persist_enabled():
                try:
                    asyncio.create_task(_persist_to_pg(existing, self._uid))
                except Exception:
                    pass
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
        if _pg_persist_enabled():
            try:
                asyncio.create_task(_persist_to_pg(entry, self._uid))
            except Exception:
                pass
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