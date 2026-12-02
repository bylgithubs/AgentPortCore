from __future__ import annotations

from typing import TYPE_CHECKING, cast

from agentportcore.engine.domain.ports.knowledge_base import (
    KnowledgeBase,
    KnowledgeFile,
    KnowledgeFileVersion,
    RetrievalStrategy,
)

if TYPE_CHECKING:
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase as KBModel
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile as FileModel
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeFileVersion as FileVersionModel


def kb_model_to_domain(m: KBModel) -> KnowledgeBase:
    return KnowledgeBase(
        id=m.id,
        uid=m.uid,
        name=m.name,
        description=m.description,
        project_id=m.project_id,
        classification=getattr(m, "classification", None) or "internal",
        chunk_size=m.chunk_size or 512,
        chunk_overlap=m.chunk_overlap or 64,
        chunking_strategy=m.chunking_strategy or "recursive",
        embedding_model=m.embedding_model or "text-embedding-3-small",
        embedding_dim=m.embedding_dim or 1536,
        retrieval_strategy=cast("RetrievalStrategy", m.retrieval_strategy or "hybrid_rerank"),
        reranker_enabled=bool(m.reranker_enabled),
        reranker_model=m.reranker_model or "bge-reranker-v2-m3",
        bm25_weight=m.bm25_weight or 0.4,
        vector_weight=m.vector_weight or 0.6,
        rrf_k=m.rrf_k or 60,
        max_chunks=m.max_chunks,
        chunk_count=m.chunk_count or 0,
        file_count=m.file_count or 0,
        extra_metadata=m.extra_metadata or {},
        is_deleted=bool(m.is_deleted),
        created_at=m.created_at.isoformat() if m.created_at else "",
        updated_at=m.updated_at.isoformat() if m.updated_at else "",
    )


def file_model_to_domain(m: FileModel) -> KnowledgeFile:
    return KnowledgeFile(
        id=m.id,
        kb_id=m.kb_id,
        uid=m.uid,
        filename=m.filename,
        source_path=m.source_path,
        content_type=m.content_type,
        mime_type=getattr(m, "mime_type", None),
        thumbnail_url=getattr(m, "thumbnail_url", None),
        status=m.status,
        content_hash=m.content_hash,
        file_size=m.file_size,
        chunk_count=m.chunk_count or 0,
        token_count=m.token_count or 0,
        error_message=m.error_message,
        parent_id=m.parent_id,
        is_folder=bool(m.is_folder),
        version=m.version or 1,
        created_at=m.created_at.isoformat() if m.created_at else "",
        updated_at=m.updated_at.isoformat() if m.updated_at else "",
    )


def file_version_model_to_domain(m: FileVersionModel) -> KnowledgeFileVersion:
    return KnowledgeFileVersion(
        id=m.id,
        file_id=m.file_id,
        kb_id=m.kb_id,
        uid=m.uid,
        version=m.version,
        content_hash=m.content_hash,
        file_size=m.file_size,
        chunk_count=m.chunk_count,
        status=m.status,
        snapshot=m.snapshot or {},
        created_at=m.created_at.isoformat() if m.created_at else "",
    )
