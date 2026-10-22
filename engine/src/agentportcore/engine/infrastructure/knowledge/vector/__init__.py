from __future__ import annotations

from agentportcore.engine.domain.ports.vector_store import VectorHit, VectorStorePort
from agentportcore.engine.infrastructure.knowledge.vector.milvus_store import MilvusVectorStore
from agentportcore.engine.infrastructure.knowledge.vector.pgvector_store import PgVectorStore
from agentportcore.engine.infrastructure.knowledge.vector.qdrant_store import QdrantVectorStore

_backend_factory: dict[str, VectorStorePort] = {}


def get_vector_backend(backend: str | None = None) -> VectorStorePort:
    global _backend_factory
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    name = (backend or s.knowledge_vector_backend or "pgvector").lower()

    if name in _backend_factory:
        return _backend_factory[name]

    if name == "pgvector":
        store = PgVectorStore()
    elif name == "qdrant":
        store = QdrantVectorStore(
            url=s.knowledge_qdrant_url,
            api_key=s.knowledge_qdrant_api_key,
        )
    elif name == "milvus":
        store = MilvusVectorStore(
            host=s.knowledge_milvus_host,
            port=s.knowledge_milvus_port,
            user=s.knowledge_milvus_user,
            password=s.knowledge_milvus_password,
            db_name=s.knowledge_milvus_db,
        )
    else:
        raise ValueError(f"Unknown vector backend: {name}. Supported: pgvector, qdrant, milvus")

    _backend_factory[name] = store
    return store


def invalidate_vector_backends() -> None:
    global _backend_factory
    _backend_factory = {}


__all__ = [
    "MilvusVectorStore",
    "PgVectorStore",
    "QdrantVectorStore",
    "VectorHit",
    "VectorStorePort",
    "get_vector_backend",
    "invalidate_vector_backends",
]
