from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable


class QuotaExceeded(Exception):
    def __init__(self, resource: str, current: int, limit: int) -> None:
        self.resource = resource
        self.current = current
        self.limit = limit
        super().__init__(f"Quota exceeded for {resource}: {current}/{limit}")


RetrievalStrategy = Literal[
    "vector",
    "bm25",
    "hybrid",
    "hybrid_rerank",
    "graph",
    "hybrid_graph",
]


@dataclass
class KnowledgeBaseSpec:
    name: str
    description: str | None = None
    project_id: int | None = None
    classification: str = "internal"
    chunk_size: int = 512
    chunk_overlap: int = 64
    chunking_strategy: str = "recursive"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    retrieval_strategy: RetrievalStrategy = "hybrid_rerank"
    reranker_enabled: bool = False
    reranker_model: str = "bge-reranker-v2-m3"
    bm25_weight: float = 0.4
    vector_weight: float = 0.6
    rrf_k: int = 60
    max_chunks: int | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class KnowledgeBase:
    id: str
    uid: str
    name: str
    description: str | None = None
    project_id: int | None = None
    classification: str = "internal"
    chunk_size: int = 512
    chunk_overlap: int = 64
    chunking_strategy: str = "recursive"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    retrieval_strategy: RetrievalStrategy = "hybrid_rerank"
    reranker_enabled: bool = False
    reranker_model: str = "bge-reranker-v2-m3"
    bm25_weight: float = 0.4
    vector_weight: float = 0.6
    rrf_k: int = 60
    max_chunks: int | None = None
    chunk_count: int = 0
    file_count: int = 0
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    is_deleted: bool = False
    created_at: str = ""
    updated_at: str = ""


@dataclass
class KnowledgeFile:
    id: str
    kb_id: str
    uid: str
    filename: str
    source_path: str | None = None
    content_type: str = "text"
    mime_type: str | None = None
    thumbnail_url: str | None = None
    status: str = "uploaded"
    content_hash: str | None = None
    file_size: int | None = None
    chunk_count: int = 0
    token_count: int = 0
    error_message: str | None = None
    parent_id: str | None = None
    is_folder: bool = False
    version: int = 1
    created_at: str = ""
    updated_at: str = ""


@dataclass
class KnowledgeFileVersion:
    id: str
    file_id: str
    kb_id: str
    uid: str
    version: int
    content_hash: str | None = None
    file_size: int | None = None
    chunk_count: int | None = None
    status: str | None = None
    snapshot: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""


@dataclass
class ChunkInput:
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    chunk_index: int | None = None


@dataclass
class KnowledgeChunk:
    id: str
    kb_id: str
    uid: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    chunk_index: int | None = None
    file_id: str | None = None
    version: int = 1
    distance: float = 0.0
    created_at: str = ""
    updated_at: str = ""


@dataclass
class SearchResult:
    chunk_id: str
    content: str
    kb_id: str | None = None
    uid: str | None = None
    file_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    dense_score: float | None = None
    sparse_score: float | None = None
    graph_score: float | None = None
    trgm_score: float | None = None
    rrf_score: float | None = None
    final_score: float | None = None
    source: str = "unknown"


@runtime_checkable
class KBSearchPort(Protocol):
    async def search(
        self,
        kb_ids: list[str],
        query: str,
        *,
        uid: str,
        top_k: int = 10,
        retrieval_strategy: RetrievalStrategy | None = None,
        filters: dict[str, Any] | None = None,
        skip_acl_check: bool = False,
    ) -> list[SearchResult]: ...


@runtime_checkable
class KBVersionPort(Protocol):
    async def snapshot_file_version(
        self,
        kb_id: str,
        file_id: str,
        *,
        uid: str,
    ) -> KnowledgeFileVersion: ...
    async def list_file_versions(
        self,
        kb_id: str,
        file_id: str,
        *,
        uid: str,
    ) -> list[KnowledgeFileVersion]: ...
    async def rollback_file(
        self,
        kb_id: str,
        file_id: str,
        target_version: int,
        *,
        uid: str,
    ) -> KnowledgeFile: ...


@runtime_checkable
class KnowledgeBasePort(KBSearchPort, KBVersionPort, Protocol):
    async def create_kb(self, spec: KnowledgeBaseSpec, *, uid: str) -> KnowledgeBase: ...
    async def get_kb(self, kb_id: str, *, uid: str) -> KnowledgeBase | None: ...
    async def list_kbs(self, *, uid: str, project_id: int | None = None) -> list[KnowledgeBase]: ...
    async def update_kb(self, kb_id: str, patch: dict[str, Any], *, uid: str) -> KnowledgeBase: ...
    async def delete_kb(self, kb_id: str, *, uid: str, hard: bool = False) -> None: ...

    async def add_file(
    self,
    kb_id: str,
    file_path: str,
    *,
    uid: str,
    filename: str | None = None,
    content_type: str | None = None,
    mime_type: str | None = None,
    thumbnail_url: str | None = None,
    parent_id: str | None = None,
    token_count: int = 0,
    file_size: int | None = None,
    content_hash: str | None = None,
) -> KnowledgeFile: ...
    async def list_files(self, kb_id: str, *, uid: str) -> list[KnowledgeFile]: ...
    async def delete_file(self, kb_id: str, file_id: str, *, uid: str) -> None: ...
    async def find_file_by_hash(
        self,
        kb_id: str,
        content_hash: str,
        *,
        uid: str,
    ) -> KnowledgeFile | None: ...

    async def add_chunks(
        self,
        kb_id: str,
        chunks: list[ChunkInput],
        *,
        uid: str,
        per_chunk_callback: Any | None = None,
    ) -> list[str]: ...
    async def update_chunk(
        self,
        kb_id: str,
        chunk_id: str,
        *,
        uid: str,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None: ...
    async def delete_chunk(self, kb_id: str, chunk_id: str, *, uid: str) -> None: ...
    async def list_chunk_versions(
        self,
        kb_id: str,
        chunk_id: str,
        *,
        uid: str,
    ) -> list[dict[str, Any]]: ...
    async def restore_chunk_version(
        self,
        kb_id: str,
        chunk_id: str,
        version_id: str,
        *,
        uid: str,
    ) -> None: ...

    async def reembed_batch(
        self,
        kb_id: str,
        chunks: list[dict[str, Any]],
        *,
        uid: str,
        embedding_model: str,
    ) -> list[str]: ...
    async def get_stats(self, *, uid: str) -> dict[str, int]: ...
