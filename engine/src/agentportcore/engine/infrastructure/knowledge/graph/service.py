from __future__ import annotations

from typing import Any

from loguru import logger

from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeGraphEntity,
    KnowledgeGraphRelation,
)


async def extract_and_persist_graph_for_file(
    *,
    kb_id: str,
    uid: str,
    file_id: str,
    file_name: str,
    chunks: list,
    enabled: bool = True,
) -> dict[str, int]:
    if not enabled or not chunks:
        return {"entities": 0, "relations": 0}

    try:
        from agentportcore.engine.infrastructure.knowledge.graph.extractor_llm import LlmGraphExtractor

        extractor = LlmGraphExtractor()

        merged_text = "\n\n".join(
            getattr(c, "content", str(c)) for c in chunks[:20]
        )
        if not merged_text.strip():
            return {"entities": 0, "relations": 0}

        result = await extractor.extract(merged_text)
        if not result or not result.entities:
            return {"entities": 0, "relations": 0}

        async with db_manager.session(uid=uid) as db:
            entities_added = 0
            for ent in result.entities:
                existing = (
                    await db.execute(
                        KnowledgeGraphEntity.__table__.select().where(
                            KnowledgeGraphEntity.kb_id == kb_id,
                            KnowledgeGraphEntity.uid == uid,
                            KnowledgeGraphEntity.name == ent.text,
                            KnowledgeGraphEntity.file_id == file_id,
                        )
                    )
                ).scalar_one_or_none() if hasattr(KnowledgeGraphEntity, "__table__") else None

                if existing is None:
                    db.add(
                        KnowledgeGraphEntity(
                            id=f"ge_{_short()}",
                            kb_id=kb_id,
                            uid=uid,
                            file_id=file_id,
                            file_name=file_name,
                            name=ent.text,
                            label=ent.label,
                            attributes=getattr(ent, "attributes", None) or {},
                        )
                    )
                    entities_added += 1

            relations_added = 0
            for rel in result.relations:
                db.add(
                    KnowledgeGraphRelation(
                        id=f"gr_{_short()}",
                        kb_id=kb_id,
                        uid=uid,
                        file_id=file_id,
                        source_text=rel.source.text if hasattr(rel.source, "text") else str(rel.get("source", "")),
                        target_text=rel.target.text if hasattr(rel.target, "text") else str(rel.get("target", "")),
                        source_label=rel.source.label if hasattr(rel.source, "label") else "",
                        target_label=rel.target.label if hasattr(rel.target, "label") else "",
                        relation_label=rel.label,
                        relation_text=rel.text,
                    )
                )
                relations_added += 1

            logger.info(
                f"graph extracted for file={file_id}: +{entities_added} entities, +{relations_added} relations"
            )
            return {"entities": entities_added, "relations": relations_added}

    except Exception as exc:
        logger.warning(f"graph extraction skipped for file={file_id}: {exc}")
        return {"entities": 0, "relations": 0}


async def purge_graph_for_file(*, kb_id: str, uid: str, file_id: str) -> dict[str, int]:
    from sqlalchemy import delete

    async with db_manager.session(uid=uid) as db:
        e_count = (
            await db.execute(
                delete(KnowledgeGraphEntity).where(
                    KnowledgeGraphEntity.kb_id == kb_id,
                    KnowledgeGraphEntity.uid == uid,
                    KnowledgeGraphEntity.file_id == file_id,
                )
            )
        ).rowcount or 0

        r_count = (
            await db.execute(
                delete(KnowledgeGraphRelation).where(
                    KnowledgeGraphRelation.kb_id == kb_id,
                    KnowledgeGraphRelation.uid == uid,
                    KnowledgeGraphRelation.file_id == file_id,
                )
            )
        ).rowcount or 0

    if e_count > 0 or r_count > 0:
        logger.info(f"graph purged for file={file_id}: -{e_count} entities, -{r_count} relations")
    return {"entities": -e_count, "relations": -r_count}


async def purge_graph_for_kb(*, kb_id: str, uid: str) -> dict[str, int]:
    from sqlalchemy import delete

    async with db_manager.session(uid=uid) as db:
        e_count = (
            await db.execute(
                delete(KnowledgeGraphEntity).where(
                    KnowledgeGraphEntity.kb_id == kb_id,
                    KnowledgeGraphEntity.uid == uid,
                )
            )
        ).rowcount or 0

        r_count = (
            await db.execute(
                delete(KnowledgeGraphRelation).where(
                    KnowledgeGraphRelation.kb_id == kb_id,
                    KnowledgeGraphRelation.uid == uid,
                )
            )
        ).rowcount or 0

    logger.info(f"graph purged for kb={kb_id}: -{e_count} entities, -{r_count} relations")
    return {"entities": -e_count, "relations": -r_count}


def _short() -> str:
    import uuid

    return uuid.uuid4().hex[:12]