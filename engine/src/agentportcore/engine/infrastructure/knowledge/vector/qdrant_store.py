from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.vector_store import VectorHit, VectorStorePort
from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


class QdrantVectorStore(VectorStorePort):
    def __init__(
        self,
        *,
        url: str = "http://localhost:6333",
        api_key: str | None = None,
    ) -> None:
        self._url = url
        self._api_key = api_key
        self._client = None

    def _get_client(self):
        try:
            from qdrant_client import QdrantClient
        except ImportError:
            logger.warning("qdrant_client not installed, QdrantVectorStore is a stub")
            return None
        if self._client is None:
            self._client = QdrantClient(url=self._url, api_key=self._api_key)
        return self._client

    async def create_table(self, table_name: str, dim: int) -> None:
        client = self._get_client()
        if client is None:
            return
        from qdrant_client.models import Distance, VectorParams

        collections = client.get_collections().collections
        names = [c.name for c in collections]
        if table_name not in names:
            client.create_collection(
                collection_name=table_name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )
            logger.info(f"Qdrant collection '{table_name}' created (dim={dim})")

    async def ensure_index(self, table_name: str, index_type: str = "hnsw") -> None:
        logger.info(f"Qdrant index '{index_type}' for '{table_name}' (managed by Qdrant internally)")

    @traced("vector_store.qdrant.upsert")
    async def upsert(
        self,
        table_name: str,
        rows: list[dict[str, Any]],
        *,
        dim: int,
    ) -> None:
        client = self._get_client()
        if client is None:
            return
        from qdrant_client.models import PointStruct

        points = []
        for row in rows:
            points.append(
                PointStruct(
                    id=row["id"],
                    vector=row["embedding"],
                    payload={
                        "kb_id": row.get("kb_id"),
                        "uid": row.get("uid"),
                        "file_id": row.get("file_id"),
                        "content": row.get("content"),
                        "chunk_index": row.get("chunk_index"),
                        "metadata": row.get("extra_metadata", {}),
                        "is_deleted": False,
                    },
                )
            )
        if points:
            client.upsert(collection_name=table_name, points=points)

    @traced("vector_store.qdrant.search")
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
        client = self._get_client()
        if client is None:
            return []

        from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue

        qdrant_filter = None
        must_conditions = []
        if kb_ids:
            must_conditions.append(FieldCondition(key="kb_id", match=MatchAny(any=kb_ids)))
        if uid:
            must_conditions.append(FieldCondition(key="uid", match=MatchValue(value=uid)))
        must_conditions.append(FieldCondition(key="is_deleted", match=MatchValue(value=False)))
        if must_conditions:
            qdrant_filter = Filter(must=must_conditions)

        results = client.search(
            collection_name=table_name,
            query_vector=query_embedding,
            query_filter=qdrant_filter,
            limit=top_k,
        )
        hits: list[VectorHit] = []
        for r in results:
            payload = r.payload or {}
            hits.append(
                VectorHit(
                    chunk_id=str(r.id),
                    content=payload.get("content", ""),
                    score=float(r.score),
                    kb_id=payload.get("kb_id"),
                    uid=payload.get("uid"),
                    file_id=payload.get("file_id"),
                    metadata=payload.get("metadata", {}),
                )
            )
        return hits

    async def delete_by_ids(self, table_name: str, ids: list[str]) -> None:
        client = self._get_client()
        if client is None:
            return
        client.delete(collection_name=table_name, points_selector=ids)

    @traced("vector_store.soft_delete_by_kb", attr_keys=("table_name", "kb_id",))
    async def soft_delete_by_kb(self, table_name: str, kb_id: str) -> None:
        client = self._get_client()
        if client is None:
            return
        from qdrant_client.models import FieldCondition, Filter, MatchValue, PointIdsList

        points = client.scroll(
            collection_name=table_name,
            scroll_filter=Filter(must=[FieldCondition(key="kb_id", match=MatchValue(value=kb_id))]),
            limit=1000,
        )
        point_ids = [p.id for p in points[0]]
        if point_ids:
            client.delete(collection_name=table_name, points_selector=PointIdsList(points=point_ids))
