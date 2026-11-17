from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from loguru import logger


_DAG_DISTILL_PROMPT = (
    "你是一个执行流程提炼专家。给定一个 DAG 工作流的执行步骤序列，"
    "请提炼出可复用的'隐性流程'描述：包括关键决策点、工具调用顺序、"
    "数据流转路径、以及对同类任务的通用处理范式。"
    "输出简洁的步骤化描述，不要包含原始执行结果的细节。"
)


@dataclass
class ProceduralMemoryEntry:
    id: str
    content: str
    trigger: str | None = None
    name: str = ""
    scope: str = "agent"
    agent_slug: str | None = None
    plan_graph: dict[str, Any] = field(default_factory=dict)
    success_count: int = 0
    fail_count: int = 0
    confidence: float = 0.6
    quality_score: float = 0.5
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
    entry: ProceduralMemoryEntry, embedding: list[float] | None, tsv: str | None, uid: str | None
) -> None:
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry
        from sqlalchemy import select

        db = db_manager
        async with db.session(uid=uid) as session:
            existing_pg = (await session.execute(
                select(AgentProceduralEntry).where(
                    AgentProceduralEntry.id == entry.id,
                    AgentProceduralEntry.uid == (uid or "default"),
                )
            )).scalars().first()

            final_embedding = embedding
            final_tsv = tsv
            if existing_pg is not None:
                if final_embedding is None:
                    final_embedding = existing_pg.embedding
                if final_tsv is None:
                    final_tsv = existing_pg.content_tsv

            pg_entry = AgentProceduralEntry(
                id=entry.id,
                uid=uid or "default",
                agent_slug=entry.agent_slug,
                scope=entry.scope,
                trigger=entry.trigger,
                name=entry.name,
                content=entry.content,
                plan_graph=entry.plan_graph,
                embedding=final_embedding,
                content_tsv=final_tsv,
                success_count=entry.success_count,
                fail_count=entry.fail_count,
                confidence=entry.confidence,
                quality_score=entry.quality_score,
                access_count=entry.access_count,
                created_at=datetime.fromisoformat(entry.created_at) if entry.created_at else None,
            )
            await session.merge(pg_entry)
            await session.commit()
    except Exception as exc:
        logger.debug(f"procedural memory persist to pg failed: {exc}")


async def _seed_from_pg(store: "ProceduralMemoryStore", uid: str | None) -> int:
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry
        from sqlalchemy import select

        db = db_manager
        count = 0
        async with db.read_session(uid=uid) as session:
            stmt = select(AgentProceduralEntry).where(AgentProceduralEntry.uid == (uid or "default"))
            result = await session.execute(stmt)
            for row in result.scalars().all():
                if row.id in store._entries:
                    continue
                store._entries[row.id] = ProceduralMemoryEntry(
                    id=row.id,
                    content=row.content,
                    trigger=row.trigger,
                    name=row.name or "",
                    scope=row.scope or "agent",
                    agent_slug=row.agent_slug,
                    plan_graph=dict(row.plan_graph or {}),
                    success_count=int(row.success_count or 0),
                    fail_count=int(row.fail_count or 0),
                    confidence=float(row.confidence or 0.6),
                    quality_score=float(row.quality_score or 0.5),
                    access_count=int(row.access_count or 0),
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
        name: str = "",
        scope: str = "agent",
        agent_slug: str | None = None,
        plan_graph: dict[str, Any] | None = None,
        confidence: float = 0.6,
        quality_score: float = 0.5,
        success_count: int = 0,
        fail_count: int = 0,
    ) -> str:
        from agentportcore.engine.agents.memory.audit_service import MemoryAuditService
        from agentportcore.engine.agents.memory.dedup_service import MemoryDedupService

        is_dup, dup_id = await MemoryDedupService(self._uid).is_duplicate(content, memory_type="procedural")
        if is_dup and dup_id:
            existing = self._entries.get(dup_id)
            if existing is None and _pg_persist_enabled():
                existing = await self._load_entry_from_pg(dup_id)
            if existing is not None:
                existing.success_count += success_count
                existing.fail_count += fail_count
                if success_count > 0 and fail_count == 0:
                    existing.confidence = min(1.0, existing.confidence + 0.1)
                elif fail_count > 0 and success_count == 0:
                    existing.confidence = max(0.1, existing.confidence * 0.7)
                else:
                    total = existing.success_count + existing.fail_count
                    if total > 0:
                        existing.confidence = (existing.success_count + 1.0) / (total + 2.0)
                existing.quality_score = min(1.0, max(0.1, existing.quality_score + (0.1 if success_count > 0 else -0.1 if fail_count > 0 else 0)))
                if plan_graph and not existing.plan_graph:
                    existing.plan_graph = plan_graph
                if _pg_persist_enabled():
                    asyncio.create_task(_persist_to_pg(existing, None, None, self._uid))
                try:
                    await MemoryAuditService(self._uid).log(
                        action="update",
                        memory_type="procedural",
                        memory_id=dup_id,
                        new_value=f"success_count={existing.success_count}, fail_count={existing.fail_count}, confidence={existing.confidence:.3f}",
                        source="distiller",
                    )
                except Exception:
                    pass
                logger.info(
                    f"procedural memory updated: {dup_id} "
                    f"(success={existing.success_count}, fail={existing.fail_count}, confidence={existing.confidence:.3f})"
                )
                return dup_id

        entry_id = uuid.uuid4().hex
        entry = ProceduralMemoryEntry(
            id=entry_id,
            content=content,
            trigger=trigger,
            name=name,
            scope=scope,
            agent_slug=agent_slug,
            plan_graph=plan_graph or {},
            success_count=success_count,
            fail_count=fail_count,
            confidence=confidence,
            quality_score=quality_score,
        )
        self._entries[entry_id] = entry

        embedding: list[float] | None = None
        tsv: str | None = None
        if _pg_persist_enabled():
            try:
                from agentportcore.engine.application import deps

                embs = await deps.embeddings.embed([content[:2000]])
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
            action="create",
            memory_type="procedural",
            memory_id=entry_id,
            new_value=content[:2000],
            source="distiller",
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
        """将工具调用序列存储为过程记忆（兼容旧调用方）。"""
        content = f"[{agent_id}] Trigger: {trigger}\nSteps:\n" + "\n".join(
            f"- {s}" for s in steps
        )
        return await self.store(
            content=content,
            trigger=trigger,
            name=f"sequence:{agent_id}:{trigger[:40]}",
            scope="agent",
            agent_slug=agent_id,
            plan_graph={"steps": steps},
            confidence=0.8 if success else 0.3,
            quality_score=1.0 if success else 0.3,
            success_count=1 if success else 0,
            fail_count=0 if success else 1,
        )

    async def distill_from_dag(self, dag_run_result: dict[str, Any]) -> str:
        """从 DAG 执行结果中蒸馏过程记忆：trigger=用户诉求，content=LLM 提炼的隐性流程，plan_graph=DAG 结构。"""
        try:
            trigger = str(dag_run_result.get("trigger") or dag_run_result.get("user_query") or "")[:500]
            steps = dag_run_result.get("steps") or dag_run_result.get("tool_sequence") or []
            plan_graph = dag_run_result.get("plan_graph") or dag_run_result.get("dag") or {}
            success = bool(dag_run_result.get("success", True))
            agent_slug = dag_run_result.get("agent_slug")

            step_lines = []
            from agentportcore.engine.domain.entities.task_result import task_result_to_text
            for i, s in enumerate(steps):
                if isinstance(s, dict):
                    tool = s.get("tool") or s.get("name") or s.get("agent_slug", "")
                    desc = s.get("description") or s.get("task", "")
                    result = task_result_to_text(s.get("result", s.get("output", "")))[:200]
                    step_lines.append(f"{i+1}. [{tool}] {desc} -> {result}")
                else:
                    step_lines.append(f"{i+1}. {task_result_to_text(s)[:200]}")
            raw_content = f"Trigger: {trigger}\nSteps:\n" + "\n".join(step_lines)

            content = raw_content
            try:
                from agentportcore.engine.application import deps
                from agentportcore.engine.config.settings import get_settings

                settings = get_settings()
                model = settings.memory_distill_llm_model or settings.default_llm_model
                llm = deps.llm_gateway
                response = await llm.chat(
                    messages=[
                        {"role": "system", "content": _DAG_DISTILL_PROMPT},
                        {"role": "user", "content": raw_content[:4000]},
                    ],
                    model=model,
                    temperature=0.2,
                )

                from agentportcore.engine.agents.memory._llm_text import extract_llm_text

                distilled = extract_llm_text(response).strip()
                if distilled:
                    content = f"## 隐性流程\n{distilled}\n\n## 原始步骤\n" + "\n".join(step_lines)
            except Exception as llm_exc:
                logger.debug(f"distill_from_dag llm refine failed, fallback to raw: {llm_exc}")

            return await self.store(
                content=content,
                trigger=trigger,
                name=f"dag:{trigger[:40]}" if trigger else "dag:unknown",
                scope="agent",
                agent_slug=agent_slug,
                plan_graph=plan_graph,
                confidence=0.8 if success else 0.3,
                quality_score=1.0 if success else 0.3,
                success_count=1 if success else 0,
                fail_count=0 if success else 1,
            )
        except Exception as exc:
            logger.debug(f"distill_from_dag failed: {exc}")
            return ""

    async def _load_entry_from_pg(self, entry_id: str) -> ProceduralMemoryEntry | None:
        """从 PG 加载单条过程记忆到内存（用于重复记忆更新时确保数据完整）。"""
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import AgentProceduralEntry
            from sqlalchemy import select

            db = db_manager
            async with db.read_session(uid=self._uid) as session:
                stmt = select(AgentProceduralEntry).where(
                    AgentProceduralEntry.id == entry_id,
                    AgentProceduralEntry.uid == (self._uid or "default"),
                )
                row = (await session.execute(stmt)).scalars().first()
                if row is None:
                    return None
                entry = ProceduralMemoryEntry(
                    id=row.id,
                    content=row.content,
                    trigger=row.trigger,
                    name=row.name or "",
                    scope=row.scope or "agent",
                    agent_slug=row.agent_slug,
                    plan_graph=dict(row.plan_graph or {}),
                    success_count=int(row.success_count or 0),
                    fail_count=int(row.fail_count or 0),
                    confidence=float(row.confidence or 0.6),
                    quality_score=float(row.quality_score or 0.5),
                    access_count=int(row.access_count or 0),
                )
                self._entries[row.id] = entry
                return entry
        except Exception as exc:
            logger.debug(f"_load_entry_from_pg failed: {exc}")
            return None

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