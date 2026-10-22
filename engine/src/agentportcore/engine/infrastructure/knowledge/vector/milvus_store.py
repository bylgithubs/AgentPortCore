from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.vector_store import VectorHit, VectorStorePort
from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced


class MilvusVectorStore(VectorStorePort):
    def __init__(
        self,
        *,
        host: str = "localhost",
        port: int = 19530,
        user: str = "root",
        password: str | None = None,
        db_name: str = "default",
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._db_name = db_name
        self._collection_name = "agentportcore_knowledge"
        self._client = None

    def _get_client(self):
        try:
            from pymilvus import MilvusClient
        except ImportError:
            logger.warning("pymilvus not installed, MilvusVectorStore is a stub")
            return None
        if self._client is None:
            uri = f"http://{self._host}:{self._port}"
            self._client = MilvusClient(uri=uri, db_name=self._db_name)
        return self._client

    async def create_table(self, table_name: str, dim: int) -> None:
        client = self._get_client()
        if client is None:
            return
        self._collection_name = table_name
        if client.has_collection(table_name):
            return
        client.create_collection(
            collection_name=table_name,
            dimension=dim,
            primary_field_name="id",
            metric_type="COSINE",
            vector_field_name="embedding",
        )
        logger.info(f"Milvus collection '{table_name}' created (dim={dim})")

    async def ensure_index(self, table_name: str, index_type: str = "HNSW") -> None:
        client = self._get_client()
        if client is None:
            return
        self._collection_name = table_name
        try:
            client.create_index(
                collection_name=table_name,
                vector_field_name="embedding",
                index_params={
                    "index_type": index_type,
                    "metric_type": "COSINE",
                    "params": {"M": 16, "efConstruction": 256},
                },
            )
        except Exception as exc:
            logger.debug(f"Milvus index creation skipped: {exc}")

    @traced("vector_store.milvus.upsert")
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
        self._collection_name = table_name
        data = []
        for row in rows:
            data.append(
                {
                    "id": row["id"],
                    "embedding": row["embedding"],
                    "kb_id": row.get("kb_id"),
                    "uid": row.get("uid"),
                    "file_id": row.get("file_id"),
                    "content": row.get("content"),
                    "chunk_index": row.get("chunk_index"),
                    "extra_metadata": row.get("extra_metadata", {}),
                    "is_deleted": False,
                }
            )
        if data:
            client.upsert(collection_name=table_name, data=data)

    @traced("vector_store.milvus.search")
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
        self._collection_name = table_name
        expr_parts = ["is_deleted == False"]
        if kb_ids:
            kb_list = ", ".join(f'"{k}"' for k in kb_ids)
            expr_parts.append(f"kb_id in [{kb_list}]")
        if uid:
            expr_parts.append(f'uid == "{uid}"')
        expr = " && ".join(expr_parts)

        results = client.search(
            collection_name=table_name,
            data=[query_embedding],
            limit=top_k,
            filter=expr,
            output_fields=["kb_id", "uid", "file_id", "content", "extra_metadata"],
        )

        hits: list[VectorHit] = []
        for group in results or []:
            for r in group:
                entity = r.get("entity", {})
                hits.append(
                    VectorHit(
                        chunk_id=str(r.get("id", "")),
                        content=entity.get("content", ""),
                        score=float(r.get("distance", 0.0)),
                        kb_id=entity.get("kb_id"),
                        uid=entity.get("uid"),
                        file_id=entity.get("file_id"),
                        metadata=entity.get("extra_metadata", {}),
                    )
                )
        return hits

    async def delete_by_ids(self, table_name: str, ids: list[str]) -> None:
        client = self._get_client()
        if client is None:
            return
        id_list = ", ".join(f'"{i}"' for i in ids)
        client.delete(collection_name=table_name, filter=f"id in [{id_list}]")

    @traced("vector_store.soft_delete_by_kb", attr_keys=("table_name", "kb_id",))
    async def soft_delete_by_kb(self, table_name: str, kb_id: str) -> None:
        client = self._get_client()
        if client is None:
            return
        client.delete(collection_name=table_name, filter=f'kb_id == "{kb_id}"')
