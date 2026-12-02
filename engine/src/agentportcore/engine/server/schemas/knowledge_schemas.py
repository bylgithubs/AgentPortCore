from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeSearchRequest(BaseModel):
    query: str
    top_k: int = Field(default=5, ge=1, le=50)
    uid: str = Field(default="default-user")


class KnowledgeSearchResponse(BaseModel):
    kb_ids: list[str] = Field(default_factory=list)
    query: str
    strategy: str = "hybrid_rerank"
    results: list[SearchResultItem] = Field(default_factory=list)


class KnowledgeAddRequest(BaseModel):
    uid: str = Field(default="default-user")
    kb_id: str = Field(default="default")
    chunks: list[dict[str, Any]]


class KnowledgeAddResponse(BaseModel):
    kb_id: str
    added: int


class GraphQueryRequest(BaseModel):
    uid: str = Field(default="default-user")
    query: str


class GraphQueryResponse(BaseModel):
    entities: list[dict[str, Any]]
    relations: list[dict[str, Any]]


class GraphTraverseRequest(BaseModel):
    uid: str = Field(default="default-user")
    start_id: str
    direction: Literal["forward", "reverse", "both"] = "forward"
    max_depth: int = Field(default=3, ge=1, le=10)


class GraphTraverseResponse(BaseModel):
    entities: list[dict[str, Any]]
    relations: list[dict[str, Any]]
    start_id: str


class GraphIngestRequest(BaseModel):
    uid: str = Field(default="default-user")
    entities: list[dict[str, Any]]
    relations: list[dict[str, Any]]


class GraphIngestResponse(BaseModel):
    entities: int
    relations: int


_RETRIEVAL_STRATEGY = Literal[
    "vector",
    "bm25",
    "hybrid",
    "hybrid_rerank",
    "graph",
    "hybrid_graph",
]

_CLASSIFICATION_LEVEL = Literal["public", "internal", "confidential", "restricted"]


class KnowledgeBaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=256)
    description: str | None = None
    project_id: int | None = None
    classification: _CLASSIFICATION_LEVEL = "internal"
    chunk_size: int = Field(default=512, ge=64, le=4096)
    chunk_overlap: int = Field(default=64, ge=0, le=1024)
    chunking_strategy: str = Field(default="recursive")
    embedding_model: str = Field(default="text-embedding-3-small")
    embedding_dim: int = Field(default=1536)
    retrieval_strategy: _RETRIEVAL_STRATEGY = "hybrid_rerank"
    reranker_enabled: bool = False
    reranker_model: str = Field(default="bge-reranker-v2-m3")
    bm25_weight: float = Field(default=0.4, ge=0.0, le=1.0)
    vector_weight: float = Field(default=0.6, ge=0.0, le=1.0)
    rrf_k: int = Field(default=60, ge=10, le=200)
    extra_metadata: dict[str, Any] = Field(default_factory=dict)
    uid: str = Field(default="default-user")


class KnowledgeBaseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = None
    classification: _CLASSIFICATION_LEVEL | None = None
    chunk_size: int | None = Field(default=None, ge=64, le=4096)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1024)
    chunking_strategy: str | None = None
    embedding_model: str | None = None
    retrieval_strategy: _RETRIEVAL_STRATEGY | None = None
    reranker_enabled: bool | None = None
    reranker_model: str | None = None
    bm25_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    vector_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    rrf_k: int | None = Field(default=None, ge=10, le=200)
    extra_metadata: dict[str, Any] | None = None


class KnowledgeBaseResponse(BaseModel):
    id: str
    uid: str
    name: str
    description: str | None = None
    project_id: int | None = None
    classification: str = "internal"
    chunk_size: int
    chunk_overlap: int
    chunking_strategy: str
    embedding_model: str
    embedding_dim: int
    retrieval_strategy: str
    reranker_enabled: bool
    reranker_model: str
    bm25_weight: float
    vector_weight: float
    rrf_k: int
    extra_metadata: dict[str, Any]
    created_at: str
    updated_at: str
    capabilities: list[str] = []


class KnowledgeFileResponse(BaseModel):
    id: str
    kb_id: str
    uid: str
    filename: str
    source_path: str | None = None
    content_type: str
    mime_type: str | None = None
    thumbnail_url: str | None = None
    status: str
    content_hash: str | None = None
    file_size: int | None = None
    chunk_count: int
    token_count: int
    error_message: str | None = None
    parent_id: str | None = None
    is_folder: bool = False
    created_at: str
    updated_at: str
    children: list[KnowledgeFileResponse] | None = None


class ChunkAddRequest(BaseModel):
    content: str = Field(..., min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    chunk_index: int | None = None


class KnowledgeChunksAddRequest(BaseModel):
    chunks: list[ChunkAddRequest]
    uid: str = Field(default="default-user")


class KnowledgeChunkUpdateRequest(BaseModel):
    content: str | None = Field(default=None, min_length=1)
    metadata: dict[str, Any] | None = None


class KnowledgeSearchMultiRequest(BaseModel):
    kb_ids: list[str]
    query: str = Field(..., min_length=1)
    top_k: int = Field(default=10, ge=1, le=50)
    retrieval_strategy: _RETRIEVAL_STRATEGY | None = None
    uid: str = Field(default="default-user")
    filters: dict[str, Any] | None = None
    chat_history: list[dict[str, Any]] | None = Field(
        default=None,
        description="Conversational history for CRAG (multi-turn context-aware retrieval). Each entry: {'role':'user|assistant', 'content':'...'}",
    )
    enable_query_expansion: bool | None = Field(
        default=None,
        description="Override knowledge_query_expansion_enabled for this request",
    )
    enable_hyde: bool | None = Field(default=None)
    enable_sentence_window: bool | None = Field(default=None)
    enable_auto_merge: bool | None = Field(default=None)


class KnowledgeSearchSingleRequest(BaseModel):
    query: str = Field(..., min_length=1)
    top_k: int = Field(default=10, ge=1, le=50)
    retrieval_strategy: _RETRIEVAL_STRATEGY | None = None
    uid: str = Field(default="default-user")
    chat_history: list[dict[str, Any]] | None = None
    enable_query_expansion: bool | None = None
    enable_hyde: bool | None = None
    enable_sentence_window: bool | None = None
    enable_auto_merge: bool | None = None


class SearchResultItem(BaseModel):
    chunk_id: str
    content: str
    metadata: dict[str, Any]
    kb_id: str | None = None
    file_id: str | None = None
    dense_score: float | None = None
    sparse_score: float | None = None
    graph_score: float | None = None
    trgm_score: float | None = None
    rrf_score: float | None = None
    final_score: float | None = None
    source: str
    citation_key: str | None = Field(
        default=None,
        description="Standard citation key for grounded answers, e.g. '[1]', '[2]', or 'KB_FILE_CHUNK'",
    )
    provenance: dict[str, Any] | None = Field(
        default=None,
        description="Rich provenance: {'retrieval_strategies': [...], 'score_breakdown': {...}, 'resolved_query': '...', 'entities': [...]}",
    )


class KnowledgeStatsResponse(BaseModel):
    kb_count: int = 0
    total_chunks: int = 0
    total_files: int = 0


class KnowledgeACLGrantRequest(BaseModel):
    grantee_uid: str = Field(..., min_length=1)
    subject_type: Literal["user", "group", "tenant"] = "user"
    role: Literal["owner", "editor", "viewer"] = "viewer"


class KnowledgeACLResponse(BaseModel):
    kb_id: str
    grantee_uid: str
    subject_type: str
    role: str
    created_at: str


class KnowledgeFolderCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=256)
    parent_id: str | None = None

class UrlIngestRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    chunking_strategy: str | None = None
    parent_id: str | None = None
    uid: str = Field(default="default-user", max_length=128)


class UrlBatchIngestRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=50)
    chunking_strategy: str | None = None
    uid: str = Field(default="default-user", max_length=128)


class WebhookPushRequest(BaseModel):
    source_url: str = Field(..., min_length=1, max_length=2048)
    content: str = ""
    file_name: str | None = None
    content_type: str | None = None
    content_base64: str | None = None
    uid: str = Field(default="default-user", max_length=128)
    signature: str | None = None
