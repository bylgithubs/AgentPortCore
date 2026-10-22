from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from agentportcore.engine.infrastructure.observability.otel_tracer import traced

if TYPE_CHECKING:
    from collections.abc import Callable

    from agentportcore.engine.domain.ports.vector_store import VectorStorePort


class VectorStoreRegistry:
    _factories: dict[str, Callable[[], VectorStorePort]] = {}
    _instances: dict[str, VectorStorePort] = {}

    @classmethod
    def register(cls, name: str, factory: Callable[[], VectorStorePort]) -> None:
        cls._factories[name] = factory
        logger.debug(f"VectorStoreRegistry registered backend: {name}")

    @classmethod
    def available_backends(cls) -> list[str]:
        return list(cls._factories.keys())

    @classmethod
    def get(cls, backend: str) -> VectorStorePort:
        if backend not in cls._factories:
            available = ", ".join(cls._factories.keys())
            raise ValueError(f"Unknown vector backend '{backend}'. Available: {available}")
        if backend not in cls._instances:
            cls._instances[backend] = cls._factories[backend]()
        return cls._instances[backend]

    @classmethod
    def reset(cls) -> None:
        cls._instances.clear()


def _register_builtin_backends() -> None:
    if VectorStoreRegistry._factories:
        return

    def _pgvector() -> VectorStorePort:
        from agentportcore.engine.infrastructure.knowledge.vector.pgvector_store import PgVectorStore

        return PgVectorStore()

    VectorStoreRegistry.register("pgvector", _pgvector)

    def _qdrant() -> VectorStorePort:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.knowledge.vector.qdrant_store import QdrantVectorStore

        s = get_settings()
        url = getattr(s, "knowledge_qdrant_url", "http://localhost:6333")
        return QdrantVectorStore(url=url)

    VectorStoreRegistry.register("qdrant", _qdrant)

    def _milvus() -> VectorStorePort:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.knowledge.vector.milvus_store import MilvusVectorStore

        s = get_settings()
        return MilvusVectorStore(
            host=getattr(s, "knowledge_milvus_host", "localhost"),
            port=int(getattr(s, "knowledge_milvus_port", 19530)),
        )

    VectorStoreRegistry.register("milvus", _milvus)


@traced("vector.get_store", attr_keys=("knowledge_vector_backend",))
def get_vector_store() -> VectorStorePort:
    _register_builtin_backends()

    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    backend = s.knowledge_vector_backend

    try:
        return VectorStoreRegistry.get(backend)
    except ValueError:
        logger.warning(f"Vector backend '{backend}' unavailable, falling back to pgvector")
        return VectorStoreRegistry.get("pgvector")
