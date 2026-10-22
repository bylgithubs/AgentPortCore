from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


@dataclass
class QuerySubgraphResult:
    entities: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class TraverseResult:
    entities: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    start_id: str = ""


@dataclass
class GraphHit:
    chunk_id: str
    content: str
    score: float
    kb_id: str | None = None
    uid: str | None = None
    file_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@traced("retrieval.graph_retrieve", attr_keys=("query", "kb_ids", "top_k",))
async def graph_retrieve(
    kb_ids: list[str],
    query: str,
    *,
    uid: str | None = None,
    top_k: int = 20,
    use_traverse: bool = True,
) -> list[GraphHit]:
    from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk
    from sqlalchemy import or_, select

    try:
        repo = PgGraphRepository()
        keywords = _extract_keywords(query)
        entity_names: set[str] = set()
        entity_ids_collected: set[str] = set()

        kb_id_for_graph = kb_ids[0] if len(kb_ids) == 1 else None
        _uid = uid or "default-user"

        for kw in keywords:
            entities = await repo.find_entities(_uid, kw, limit=5, kb_id=kb_id_for_graph)
            for ent in entities:
                entity_names.add(ent["name"].lower())
                if ent.get("id"):
                    entity_ids_collected.add(ent["id"])

        path_entity_ids: set[str] = set()
        if use_traverse and entity_ids_collected:
            for eid in list(entity_ids_collected)[:5]:
                try:
                    sub = await repo.traverse(
                        uid=_uid,
                        start_id=eid,
                        max_depth=2,
                        kb_id=kb_id_for_graph,
                    )
                    for e in sub.get("entities", []):
                        if e.get("id"):
                            path_entity_ids.add(e["id"])
                        if e.get("name"):
                            entity_names.add(e["name"].lower())
                except Exception:
                    pass

        if not entity_names:
            return []

        all_names = list(entity_names)

        async with db_manager.read_session(uid=uid) as db:
            stmt = select(KnowledgeChunk).where(
                ~KnowledgeChunk.is_deleted,
            )
            if kb_ids:
                stmt = stmt.where(KnowledgeChunk.kb_id.in_(kb_ids))
            if uid:
                stmt = stmt.where(KnowledgeChunk.uid == uid)

            ilike_conds = [KnowledgeChunk.content.ilike(f"%{name}%") for name in all_names]
            stmt = stmt.where(or_(*ilike_conds))

            result = await db.execute(stmt.limit(top_k * 3))
            chunks = result.scalars().all()

        if not chunks:
            return []

        entity_id_set = entity_ids_collected | path_entity_ids
        scored: list[GraphHit] = []
        for chunk in chunks:
            content_lower = chunk.content.lower()
            matches = sum(1 for name in all_names if name in content_lower)
            if matches == 0:
                continue

            chunk_metadata = chunk.extra_metadata or {}
            chunk_entity_ids_raw = chunk_metadata.get("graph_entity_ids", []) or []
            chunk_entity_ids = set(chunk_entity_ids_raw) if isinstance(chunk_entity_ids_raw, list) else set()

            direct_boost = 0.15 if (entity_id_set & chunk_entity_ids) else 0.0

            score = min(1.0, matches / max(1, len(all_names)) * 0.8 + 0.2 + direct_boost)
            scored.append(
                GraphHit(
                    chunk_id=chunk.id,
                    content=chunk.content,
                    score=score,
                    kb_id=chunk.kb_id,
                    uid=chunk.uid,
                    file_id=chunk.file_id,
                    metadata=chunk_metadata,
                )
            )

        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]
    except Exception as exc:
        logger.warning(f"graph retrieval failed: {exc}")
        return []


def _extract_keywords(query: str) -> list[str]:
    stopwords = {
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "shall",
        "should",
        "may",
        "might",
        "can",
        "could",
        "must",
        "of",
        "to",
        "in",
        "for",
        "on",
        "with",
        "at",
        "by",
        "from",
        "as",
        "into",
        "through",
        "what",
        "who",
        "whom",
        "whose",
        "which",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "and",
        "or",
        "but",
        "not",
        "no",
        "yes",
        "how",
        "why",
        "where",
        "when",
        "i",
        "you",
        "he",
        "she",
        "we",
        "they",
        "me",
        "him",
        "her",
        "us",
        "them",
        "my",
        "your",
        "his",
        "our",
        "their",
        "我",
        "你",
        "他",
        "她",
        "我们",
        "他们",
        "是",
        "的",
        "在",
        "和",
        "有",
        "不",
        "这",
        "那",
        "什么",
        "怎么",
        "为什么",
        "哪里",
        "什么时候",
        "吗",
        "呢",
        "吧",
        "啊",
    }
    tokens = query.split()
    keywords = []
    for t in tokens:
        t = t.strip(".,!?;:()[]{}<>\"'").lower()
        if len(t) < 2:
            continue
        if t in stopwords:
            continue
        keywords.append(t)
    return keywords[:10]


@traced("graph.query_subgraph", attr_keys=("entity_name",))
async def query_subgraph(
    uid: str,
    entity_name: str,
    depth: int = 2,
    kb_id: str | None = None,
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository

    repo = PgGraphRepository()
    return await repo.traverse(uid=uid, start_name=entity_name, max_depth=depth, kb_id=kb_id)


@traced("graph.traverse_recursive", attr_keys=("start_id",))
async def traverse_recursive(
    uid: str,
    start_id: str,
    direction: str = "out",
    max_depth: int = 2,
    kb_id: str | None = None,
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository

    repo = PgGraphRepository()
    return await repo.traverse(uid=uid, start_id=start_id, max_depth=max_depth, direction=direction, kb_id=kb_id)


@traced("graph.ingest_graph", attr_keys=("kb_id",))
async def ingest_graph(
    uid: str,
    entities: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    kb_id: str | None = None,
) -> None:
    from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository

    repo = PgGraphRepository()
    await repo.save_entities(uid=uid, entities=entities, kb_id=kb_id)
    await repo.save_relations(uid=uid, relations=relations, kb_id=kb_id)


@traced("graph.extract_and_store_graph", attr_keys=("kb_id",))
async def extract_and_store_graph(
    uid: str,
    text: str,
    kb_id: str | None = None,
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.knowledge.graph.extractor_llm import LlmGraphExtractor
    from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository

    extractor = LlmGraphExtractor()
    result = await extractor.extract(text)
    if not result.entities and not result.relations:
        return {"entities_count": 0, "relations_count": 0}

    repo = PgGraphRepository()
    ids = await repo.save_entities(uid=uid, entities=result.entities, kb_id=kb_id)
    await repo.save_relations(uid=uid, relations=result.relations, kb_id=kb_id)
    return {
        "entities_count": len(result.entities),
        "relations_count": len(result.relations),
        "entity_ids": ids,
        "kb_id": kb_id,
        "metadata": result.metadata,
    }
