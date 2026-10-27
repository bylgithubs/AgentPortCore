from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.knowledge_base import (
    ChunkInput,
    KnowledgeBase,
    KnowledgeBasePort,
    KnowledgeBaseSpec,
    KnowledgeFile,
    KnowledgeFileVersion,
    RetrievalStrategy,
    SearchResult,
)
from agentportcore.engine.infrastructure.knowledge.services.chunk_service import KnowledgeChunkService
from agentportcore.engine.infrastructure.knowledge.services.file_service import KnowledgeFileService
from agentportcore.engine.infrastructure.knowledge.services.kb_service import KnowledgeBaseService


class PostgresKnowledgeBaseAdapter(KnowledgeBasePort):
    def __init__(self) -> None:
        self._kb = KnowledgeBaseService()
        self._file = KnowledgeFileService()
        self._chunk = KnowledgeChunkService()

    async def create_kb(self, spec: KnowledgeBaseSpec, *, uid: str) -> KnowledgeBase:
        return await self._kb.create_kb(spec, uid=uid)

    async def get_kb(self, kb_id: str, *, uid: str) -> KnowledgeBase | None:
        return await self._kb.get_kb(kb_id, uid=uid)

    async def list_kbs(
        self,
        *,
        uid: str,
        project_id: int | None = None,
    ) -> list[KnowledgeBase]:
        return await self._kb.list_kbs(uid=uid, project_id=project_id)

    async def update_kb(
        self,
        kb_id: str,
        patch: dict[str, Any],
        *,
        uid: str,
    ) -> KnowledgeBase:
        return await self._kb.update_kb(kb_id, patch, uid=uid)

    async def delete_kb(self, kb_id: str, *, uid: str, hard: bool = False) -> None:
        return await self._kb.delete_kb(kb_id, uid=uid, hard=hard)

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
    ) -> KnowledgeFile:
        return await self._file.add_file(
            kb_id,
            file_path,
            uid=uid,
            filename=filename,
            content_type=content_type,
            mime_type=mime_type,
            thumbnail_url=thumbnail_url,
            parent_id=parent_id,
            token_count=token_count,
            file_size=file_size,
            content_hash=content_hash,
        )

    async def list_files(self, kb_id: str, *, uid: str) -> list[KnowledgeFile]:
        return await self._file.list_files(kb_id, uid=uid)

    async def delete_file(self, kb_id: str, file_id: str, *, uid: str) -> None:
        return await self._file.delete_file(kb_id, file_id, uid=uid)

    async def snapshot_file_version(
        self,
        kb_id: str,
        file_id: str,
        *,
        uid: str,
    ) -> KnowledgeFileVersion:
        return await self._file.snapshot_file_version(kb_id, file_id, uid=uid)

    async def list_file_versions(
        self,
        kb_id: str,
        file_id: str,
        *,
        uid: str,
    ) -> list[KnowledgeFileVersion]:
        return await self._file.list_file_versions(kb_id, file_id, uid=uid)

    async def rollback_file(
        self,
        kb_id: str,
        file_id: str,
        target_version: int,
        *,
        uid: str,
    ) -> KnowledgeFile:
        return await self._file.rollback_file(kb_id, file_id, target_version, uid=uid)

    async def search(
        self,
        kb_ids: list[str],
        query: str,
        *,
        uid: str | None = None,
        top_k: int = 10,
        retrieval_strategy: RetrievalStrategy | None = None,
        filters: dict[str, Any] | None = None,
        chat_history: list[dict[str, Any]] | None = None,
        skip_acl_check: bool = False,
    ) -> list[SearchResult]:
        from agentportcore.engine.infrastructure.knowledge.retrieval.engine import hybrid_search

        return await hybrid_search(
            kb_ids,
            query,
            uid=uid,
            top_k=top_k,
            strategy=retrieval_strategy or "hybrid_rerank",
            filters=filters,
            chat_history=chat_history,
        )

    async def add_chunks(
        self,
        kb_id: str,
        chunks: list[ChunkInput],
        *,
        uid: str,
        per_chunk_callback: Any | None = None,
    ) -> list[str]:
        return await self._chunk.add_chunks(kb_id, chunks, uid=uid, per_chunk_callback=per_chunk_callback)

    async def update_chunk(
        self,
        kb_id: str,
        chunk_id: str,
        *,
        uid: str,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return await self._chunk.update_chunk(
            kb_id,
            chunk_id,
            uid=uid,
            content=content,
            metadata=metadata,
        )

    async def delete_chunk(self, kb_id: str, chunk_id: str, *, uid: str) -> None:
        return await self._chunk.delete_chunk(kb_id, chunk_id, uid=uid)

    async def list_chunk_versions(
        self,
        kb_id: str,
        chunk_id: str,
        *,
        uid: str,
    ) -> list[dict[str, Any]]:
        return await self._chunk.list_chunk_versions(kb_id, chunk_id, uid=uid)

    async def restore_chunk_version(
        self,
        kb_id: str,
        chunk_id: str,
        version_id: str,
        *,
        uid: str,
    ) -> None:
        return await self._chunk.restore_chunk_version(kb_id, chunk_id, version_id, uid=uid)

    async def get_stats(self, *, uid: str) -> dict[str, int]:
        return await self._kb.get_stats(uid=uid)

    async def reembed_batch(
        self,
        kb_id: str,
        chunks: list[dict[str, Any]],
        *,
        uid: str,
        embedding_model: str,
    ) -> list[str]:
        return await self._kb.reembed_batch(
            kb_id,
            chunks,
            uid=uid,
            embedding_model=embedding_model,
        )

    async def find_file_by_hash(
        self,
        kb_id: str,
        content_hash: str,
        *,
        uid: str,
    ) -> KnowledgeFile | None:
        return await self._kb.find_file_by_hash(kb_id, content_hash, uid=uid)


_adapter: KnowledgeBasePort | None = None


def get_knowledge_base_adapter() -> KnowledgeBasePort:
    global _adapter
    if _adapter is None:
        try:
            from agentportcore.engine.application import deps as _deps

            if getattr(_deps, "_initialized", False):
                kb = getattr(_deps, "knowledge_base", None)
                if kb is not None:
                    _adapter = kb
        except Exception:
            pass
        if _adapter is None:
            _adapter = PostgresKnowledgeBaseAdapter()
    return _adapter
