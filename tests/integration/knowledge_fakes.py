from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.vector_store import VectorHit, VectorStorePort


class DictVectorStore(VectorStorePort):
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {}

    async def create_table(self, table_name: str, dim: int) -> None:
        if table_name not in self._tables:
            self._tables[table_name] = []

    async def ensure_index(self, table_name: str, index_type: str = "hnsw") -> None:
        self._tables.setdefault(table_name, [])

    async def upsert(
        self,
        table_name: str,
        rows: list[dict[str, Any]],
        *,
        dim: int,
    ) -> None:
        self._tables.setdefault(table_name, [])
        for row in rows:
            existing = None
            for i, r in enumerate(self._tables[table_name]):
                if r["id"] == row["id"]:
                    existing = i
                    break
            if existing is not None:
                self._tables[table_name][existing] = dict(row)
            else:
                self._tables[table_name].append(dict(row))

    async def search(
        self,
        table_name: str,
        query_embedding: list[float],
        *,
        top_k: int = 10,
        dim: int,
        kb_ids: list[str] | None = None,
        uid: str | None = None,
        filters: dict[str, Any] | None = None,
    ) -> list[VectorHit]:
        rows = self._tables.get(table_name, [])
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            if row.get("is_deleted"):
                continue
            if kb_ids and row.get("kb_id") not in kb_ids:
                continue
            if uid and row.get("uid") != uid:
                continue
            emb = row.get("embedding") or []
            if not emb or len(emb) != len(query_embedding):
                continue
            dot = sum(a * b for a, b in zip(query_embedding, emb))
            norm_a = sum(a * a for a in query_embedding) ** 0.5
            norm_b = sum(b * b for b in emb) ** 0.5
            cos_sim = dot / (norm_a * norm_b) if norm_a and norm_b else 0.0
            scored.append((cos_sim, row))

        scored.sort(key=lambda x: x[0], reverse=True)
        hits: list[VectorHit] = []
        for score, row in scored[:top_k]:
            hits.append(
                VectorHit(
                    chunk_id=str(row["id"]),
                    content=row.get("content", ""),
                    score=score,
                    kb_id=row.get("kb_id"),
                    uid=row.get("uid"),
                    file_id=row.get("file_id"),
                    metadata=row.get("extra_metadata", {}),
                )
            )
        return hits

    async def delete_by_ids(self, table_name: str, ids: list[str]) -> None:
        rows = self._tables.get(table_name)
        if rows is None:
            return
        id_set = set(ids)
        self._tables[table_name] = [r for r in rows if r["id"] not in id_set]

    async def soft_delete_by_kb(self, table_name: str, kb_id: str) -> None:
        rows = self._tables.get(table_name)
        if rows is None:
            return
        for row in rows:
            if row.get("kb_id") == kb_id:
                row["is_deleted"] = True
