from __future__ import annotations

from typing import Any
from uuid import uuid4

from loguru import logger
from sqlalchemy import select, text

from agentmesh.engine.domain.ports.graph_repository import GraphRepositoryPort
from agentmesh.engine.infrastructure.postgres.database import db_manager
from agentmesh.engine.infrastructure.postgres.models import (
    KnowledgeGraphEntity,
    KnowledgeGraphRelation,
)


class PgGraphRepository(GraphRepositoryPort):
    def __init__(self) -> None:
        pass

    @staticmethod
    def _eid() -> str:
        return uuid4().hex[:32]

    async def save_entities(
        self, uid: str, entities: list[dict[str, Any]], kb_id: str | None = None
    ) -> list[str]:
        if not entities:
            return []

        names: list[str] = []
        entity_by_name: dict[str, dict[str, Any]] = {}
        for ent in entities:
            name = (ent.get("text") or "").strip()
            if name:
                names.append(name)
                entity_by_name[name] = ent

        if not names:
            return []

        async with db_manager.session() as db:
            stmt = select(KnowledgeGraphEntity).where(
                KnowledgeGraphEntity.uid == uid,
                KnowledgeGraphEntity.name.in_(names),
            )
            if kb_id:
                stmt = stmt.where(KnowledgeGraphEntity.kb_id == kb_id)
            existing_result = await db.execute(stmt)
            existing_rows = existing_result.scalars().all()
            name_to_id: dict[str, str] = {r.name: r.id for r in existing_rows}

            for name in names:
                if name in name_to_id:
                    continue
                eid = self._eid()
                ent = entity_by_name[name]
                entity = KnowledgeGraphEntity(
                    id=eid,
                    uid=uid,
                    kb_id=kb_id,
                    name=name[:256],
                    entity_type=(ent.get("label") or "UNKNOWN")[:64],
                    extra_metadata={"attributes": ent.get("attributes", [])},
                )
                db.add(entity)
                name_to_id[name] = eid

            await db.flush()

        return [name_to_id[n] for n in names]

    async def save_relations(
        self, uid: str, relations: list[dict[str, Any]], kb_id: str | None = None
    ) -> None:
        if not relations:
            return

        pending: list[tuple[str, str, str, str, str]] = []
        for rel in relations:
            src_name = (rel.get("source") or {}).get("text", "").strip()
            tgt_name = (rel.get("target") or {}).get("text", "").strip()
            rtype = (rel.get("label") or "RELATED_TO")[:128]
            rtext = rel.get("text", "")
            if not src_name or not tgt_name:
                continue
            pending.append((src_name, tgt_name, rtype, rtext, rel))

        if not pending:
            return

        async with db_manager.session() as db:
            all_names = list({p[0] for p in pending} | {p[1] for p in pending})
            ent_stmt = select(KnowledgeGraphEntity).where(
                KnowledgeGraphEntity.uid == uid,
                KnowledgeGraphEntity.name.in_(all_names),
            )
            if kb_id:
                ent_stmt = ent_stmt.where(KnowledgeGraphEntity.kb_id == kb_id)
            entities_result = await db.execute(ent_stmt)
            entity_rows = entities_result.scalars().all()
            name_to_id = {r.name: r.id for r in entity_rows}

            composite_keys: set[tuple[str, str, str, str]] = set()
            if entity_rows:
                r_stmt = select(
                    KnowledgeGraphRelation.source_entity_id,
                    KnowledgeGraphRelation.target_entity_id,
                    KnowledgeGraphRelation.relation_type,
                    KnowledgeGraphRelation.uid,
                ).where(KnowledgeGraphRelation.uid == uid)
                if kb_id:
                    r_stmt = r_stmt.where(KnowledgeGraphRelation.kb_id == kb_id)
                rel_keys_result = await db.execute(r_stmt)
                for row in rel_keys_result.fetchall():
                    composite_keys.add((row[0], row[1], row[2], row[3] or ""))

            for src_name, tgt_name, rtype, rtext, _raw_rel in pending:
                src_id = name_to_id.get(src_name)
                tgt_id = name_to_id.get(tgt_name)
                if not src_id or not tgt_id:
                    continue

                key = (src_id, tgt_id, rtype, uid)
                if key in composite_keys:
                    continue

                rid = self._eid()
                relation = KnowledgeGraphRelation(
                    id=rid,
                    uid=uid,
                    kb_id=kb_id,
                    source_entity_id=src_id,
                    target_entity_id=tgt_id,
                    relation_type=rtype,
                    extra_metadata={"text": rtext},
                )
                db.add(relation)
                composite_keys.add(key)

            await db.flush()

    async def find_entities(
        self, uid: str, keyword: str, limit: int = 20, kb_id: str | None = None
    ) -> list[dict[str, Any]]:
        async with db_manager.session() as db:
            params: dict[str, Any] = {"uid": uid, "kw": f"%{keyword}%", "limit": limit}
            extra_where = ""
            if kb_id:
                params["kb_id"] = kb_id
                extra_where = " AND kb_id = :kb_id"
            result = await db.execute(
                text(
                    "SELECT id, name, entity_type, extra_metadata "
                    "FROM knowledge_graph_entities "
                    "WHERE uid = :uid AND name ILIKE :kw"
                    f"{extra_where} "
                    "ORDER BY name "
                    "LIMIT :limit"
                ),
                params,
            )
            rows = result.fetchall()
            return [
                {
                    "id": r[0],
                    "name": r[1],
                    "entity_type": r[2],
                    "metadata": r[3],
                }
                for r in rows
            ]

    async def traverse(
        self,
        uid: str,
        start_name: str | None = None,
        start_id: str | None = None,
        max_depth: int = 2,
        direction: str = "both",
        kb_id: str | None = None,
    ) -> dict[str, Any]:
        if not start_name and not start_id:
            return {"entities": [], "relations": []}

        async with db_manager.session() as db:
            if start_id:
                seed_id = start_id
            else:
                seed_q = select(KnowledgeGraphEntity).where(
                    KnowledgeGraphEntity.uid == uid,
                    KnowledgeGraphEntity.name.ilike(f"%{start_name}%"),
                )
                if kb_id:
                    seed_q = seed_q.where(KnowledgeGraphEntity.kb_id == kb_id)
                seed = (await db.execute(seed_q)).scalar_one_or_none()
                if not seed:
                    return {"entities": [], "relations": []}
                seed_id = seed.id

            kb_filter = " AND :kb_id IS NULL" if not kb_id else " AND kb_id = :kb_id"
            fwd_sql = f"""
                WITH RECURSIVE graph_fwd AS (
                    SELECT source_entity_id AS cur_id, target_entity_id AS next_id, 1 AS depth, 'forward' AS dir
                    FROM knowledge_graph_relations
                    WHERE uid = :uid AND source_entity_id = :seed{kb_filter}
                    UNION ALL
                    SELECT source_entity_id, target_entity_id, depth + 1, 'forward'
                    FROM knowledge_graph_relations r
                    JOIN graph_fwd gt ON r.source_entity_id = gt.next_id
                    WHERE r.uid = :uid AND depth < :max_depth{kb_filter}
                )
                SELECT cur_id, next_id, dir FROM graph_fwd
            """
            rev_sql = f"""
                WITH RECURSIVE graph_rev AS (
                    SELECT target_entity_id AS cur_id, source_entity_id AS next_id, 1 AS depth, 'reverse' AS dir
                    FROM knowledge_graph_relations
                    WHERE uid = :uid AND target_entity_id = :seed{kb_filter}
                    UNION ALL
                    SELECT target_entity_id, source_entity_id, depth + 1, 'reverse'
                    FROM knowledge_graph_relations r
                    JOIN graph_rev gt ON r.target_entity_id = gt.next_id
                    WHERE r.uid = :uid AND depth < :max_depth{kb_filter}
                )
                SELECT cur_id, next_id, dir FROM graph_rev
            """

            params: dict[str, Any] = {"uid": uid, "seed": seed_id, "max_depth": max_depth, "kb_id": kb_id}
            edge_pairs: list[tuple[str, str]] = []
            if direction in ("forward", "both"):
                fwd_result = await db.execute(text(fwd_sql), params)
                for row in fwd_result.fetchall():
                    edge_pairs.append((row[0], row[1]))

            if direction in ("reverse", "both"):
                rev_result = await db.execute(text(rev_sql), params)
                for row in rev_result.fetchall():
                    edge_pairs.append((row[0], row[1]))

            edge_pairs = list(dict.fromkeys(edge_pairs))

            entity_ids: set[str] = {seed_id}
            for cur, nxt in edge_pairs:
                entity_ids.add(cur)
                entity_ids.add(nxt)

            if not entity_ids:
                return {"entities": [], "relations": []}

            e_stmt = select(KnowledgeGraphEntity).where(
                KnowledgeGraphEntity.uid == uid,
                KnowledgeGraphEntity.id.in_(list(entity_ids)),
            )
            if kb_id:
                e_stmt = e_stmt.where(KnowledgeGraphEntity.kb_id == kb_id)
            e_result = await db.execute(e_stmt)
            entities = e_result.scalars().all()
            entities_out = [
                {
                    "id": e.id,
                    "name": e.name,
                    "entity_type": e.entity_type,
                    "metadata": e.extra_metadata,
                }
                for e in entities
            ]

            relations_out: list[dict[str, Any]] = []
            for src_id, tgt_id in edge_pairs:
                r_stmt = select(KnowledgeGraphRelation).where(
                    KnowledgeGraphRelation.uid == uid,
                    KnowledgeGraphRelation.source_entity_id == src_id,
                    KnowledgeGraphRelation.target_entity_id == tgt_id,
                )
                if kb_id:
                    r_stmt = r_stmt.where(KnowledgeGraphRelation.kb_id == kb_id)
                r_result = await db.execute(r_stmt)
                for rel in r_result.scalars().all():
                    relations_out.append(
                        {
                            "id": rel.id,
                            "source_entity_id": rel.source_entity_id,
                            "target_entity_id": rel.target_entity_id,
                            "relation_type": rel.relation_type,
                            "metadata": rel.extra_metadata,
                        }
                    )

            return {"entities": entities_out, "relations": relations_out}

    async def delete_by_uid(self, uid: str) -> None:
        async with db_manager.session() as db:
            await db.execute(
                text("DELETE FROM knowledge_graph_relations WHERE uid = :uid"),
                {"uid": uid},
            )
            await db.execute(
                text("DELETE FROM knowledge_graph_entities WHERE uid = :uid"),
                {"uid": uid},
            )
            await db.flush()