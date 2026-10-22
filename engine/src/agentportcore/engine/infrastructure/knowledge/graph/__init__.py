from __future__ import annotations

from typing import TYPE_CHECKING

from agentportcore.engine.infrastructure.knowledge.graph.pg_repository import PgGraphRepository

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.graph_repository import GraphRepositoryPort

_backend_factory: dict[str, GraphRepositoryPort] = {}


def get_graph_backend(backend: str | None = None) -> GraphRepositoryPort:
    global _backend_factory
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    name = (backend or s.knowledge_graph_backend or "postgres").lower()

    if name in _backend_factory:
        return _backend_factory[name]

    if name == "postgres":
        repo: GraphRepositoryPort = PgGraphRepository()
    elif name == "neo4j":
        from agentportcore.engine.infrastructure.knowledge.graph.neo4j_repository import Neo4jGraphRepository

        repo = Neo4jGraphRepository(
            uri=s.knowledge_neo4j_uri,
            user=s.knowledge_neo4j_user,
            password=s.knowledge_neo4j_password,
            database=s.knowledge_neo4j_database,
        )
    else:
        raise ValueError(f"Unknown graph backend: {name}. Supported: postgres, neo4j")

    _backend_factory[name] = repo
    return repo


def invalidate_graph_backends() -> None:
    global _backend_factory
    _backend_factory = {}


__all__ = ["PgGraphRepository", "get_graph_backend", "invalidate_graph_backends"]
