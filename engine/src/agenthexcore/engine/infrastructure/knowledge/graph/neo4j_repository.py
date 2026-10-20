from __future__ import annotations

import contextlib
from typing import Any

from loguru import logger


class Neo4jGraphRepository:
    def __init__(
        self,
        *,
        uri: str = "bolt://localhost:7687",
        user: str = "neo4j",
        password: str | None = None,
        database: str = "neo4j",
    ) -> None:
        self._uri = uri
        self._user = user
        self._password = password
        self._database = database
        self._driver = None

    def _get_driver(self):
        try:
            from neo4j import GraphDatabase
        except ImportError:
            logger.warning("neo4j driver not installed, Neo4jGraphRepository is a stub")
            return None
        if self._driver is None:
            self._driver = GraphDatabase.driver(self._uri, auth=(self._user, self._password or ""))
        return self._driver

    async def save_entities(self, uid: str, entities: list[dict[str, Any]], kb_id: str | None = None) -> list[str]:
        driver = self._get_driver()
        if driver is None or not entities:
            return []

        names = [(e.get("text") or "").strip() for e in entities]
        names = [n for n in names if n]
        if not names:
            return []

        import uuid

        ids: list[str] = []
        with driver.session(database=self._database) as session:
            for name in names:
                eid = uuid.uuid4().hex[:32]
                label = next(
                    ((e.get("label") or "ENTITY")[:64] for e in entities if (e.get("text") or "").strip() == name),
                    "ENTITY",
                )
                session.run(
                    f"MERGE (e:{label} {{name: $name, uid: $uid, kb_id: $kb_id}}) "
                    f"ON CREATE SET e.id = $eid "
                    f"RETURN coalesce(e.id, $eid) AS id",
                    name=name,
                    uid=uid,
                    kb_id=kb_id or "",
                    eid=eid,
                )
                ids.append(eid)
        return ids

    async def save_relations(self, uid: str, relations: list[dict[str, Any]], kb_id: str | None = None) -> None:
        driver = self._get_driver()
        if driver is None or not relations:
            return

        with driver.session(database=self._database) as session:
            for rel in relations:
                src_name = (rel.get("source") or {}).get("text", "").strip()
                tgt_name = (rel.get("target") or {}).get("text", "").strip()
                rtype = (rel.get("label") or "RELATED_TO").replace(" ", "_")[:64]
                if not src_name or not tgt_name:
                    continue
                src_label = ((rel.get("source") or {}).get("label") or "ENTITY")[:64]
                tgt_label = ((rel.get("target") or {}).get("label") or "ENTITY")[:64]
                try:
                    session.run(
                        f"MATCH (s:{src_label} {{name: $src_name, uid: $uid}}), "
                        f"(t:{tgt_label} {{name: $tgt_name, uid: $uid}}) "
                        f"MERGE (s)-[:`{rtype}` {{uid: $uid, kb_id: $kb_id}}]->(t)",
                        src_name=src_name,
                        tgt_name=tgt_name,
                        uid=uid,
                        kb_id=kb_id or "",
                    )
                except Exception as exc:
                    logger.debug(f"Neo4j merge relation failed ({src_name}->{tgt_name}): {exc}")

    async def find_entities(
        self, uid: str, keyword: str, limit: int = 20, kb_id: str | None = None
    ) -> list[dict[str, Any]]:
        driver = self._get_driver()
        if driver is None:
            return []

        kw = f"(?i).*{keyword}.*"
        kb_clause = " AND e.kb_id = $kb_id" if kb_id else ""
        with driver.session(database=self._database) as session:
            result = session.run(
                f"MATCH (e) WHERE e.uid = $uid AND e.name =~ $kw{kb_clause} "
                f"RETURN e.id AS id, e.name AS name, labels(e)[0] AS entity_type, "
                f"{{}} AS metadata LIMIT $limit",
                uid=uid,
                kw=kw,
                kb_id=kb_id,
                limit=limit,
            )
            return [dict(r) for r in result]

    async def traverse(
        self,
        uid: str,
        start_name: str | None = None,
        start_id: str | None = None,
        max_depth: int = 2,
        direction: str = "both",
        kb_id: str | None = None,
    ) -> dict[str, Any]:
        driver = self._get_driver()
        if driver is None:
            return {"entities": [], "relations": []}

        where_clause = []
        params: dict[str, Any] = {"uid": uid, "max_depth": max_depth}
        if start_id:
            where_clause.append("node.id = $start_id")
            params["start_id"] = start_id
        elif start_name:
            where_clause.append("node.name = $start_name")
            params["start_name"] = start_name
        where_clause.append("node.uid = $uid")
        if kb_id:
            where_clause.append("node.kb_id = $kb_id")
            params["kb_id"] = kb_id

        if direction == "forward":
            path = f"(node)-[*..{max_depth}]->(neighbor)"
        elif direction == "reverse":
            path = f"(node)<-[*..{max_depth}]-(neighbor)"
        else:
            path = f"(node)-[*..{max_depth}]-(neighbor)"

        with driver.session(database=self._database) as session:
            result = session.run(
                f"MATCH path = {path} "
                f"WHERE {' AND '.join(where_clause)} "
                f"RETURN nodes(path) AS entities, relationships(path) AS rels "
                f"LIMIT 500",
                **params,
            )
            entities_out: list[dict[str, Any]] = []
            relations_out: list[dict[str, Any]] = []
            seen_ents: set[str] = set()
            seen_rels: set[str] = set()
            for r in result:
                for node in r["entities"]:
                    eid = node.get("id") or node.get("element_id") or str(node)
                    if eid in seen_ents:
                        continue
                    seen_ents.add(eid)
                    entities_out.append(
                        {
                            "id": eid,
                            "name": node.get("name", ""),
                            "entity_type": next(iter(node.labels))
                            if hasattr(node, "labels")
                            else node.get("entity_type", "ENTITY"),
                            "metadata": dict(node) if not hasattr(node, "labels") else {},
                        }
                    )
                for rel in r["rels"]:
                    rid = rel.get("element_id") or str(rel)
                    if rid in seen_rels:
                        continue
                    seen_rels.add(rid)
                    relations_out.append(
                        {
                            "id": rid,
                            "source_entity_id": rel.start_node.get(
                                "id",
                                rel.start_node.element_id
                                if hasattr(rel.start_node, "element_id")
                                else str(rel.start_node),
                            ),
                            "target_entity_id": rel.end_node.get(
                                "id",
                                rel.end_node.element_id if hasattr(rel.end_node, "element_id") else str(rel.end_node),
                            ),
                            "relation_type": rel.type,
                            "metadata": dict(rel),
                        }
                    )
        return {"entities": entities_out, "relations": relations_out}

    async def delete_by_uid(self, uid: str) -> None:
        driver = self._get_driver()
        if driver is None:
            return
        with driver.session(database=self._database) as session:
            session.run("MATCH (n {uid: $uid}) DETACH DELETE n", uid=uid)

    def close(self) -> None:
        if self._driver is not None:
            with contextlib.suppress(Exception):
                self._driver.close()
            self._driver = None
