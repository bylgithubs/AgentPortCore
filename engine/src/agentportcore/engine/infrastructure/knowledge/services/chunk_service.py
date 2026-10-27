from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeBase as KBModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeChunk as ChunkModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeChunkVersion as ChunkVersionModel,
)
from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.knowledge_base import ChunkInput

from agentportcore.engine.domain.ports.knowledge_base import QuotaExceeded
from sqlalchemy import select, update


class KnowledgeChunkService:
    async def add_chunks(
        self,
        kb_id: str,
        chunks: list[ChunkInput],
        *,
        uid: str,
        per_chunk_callback: Any | None = None,
    ) -> list[str]:
        from agentportcore.engine.infrastructure.embeddings.service import get_embeddings
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(
                select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid, ~KBModel.is_deleted)
            )
            kb_model = result.scalar_one_or_none()
            if kb_model is None:
                raise ValueError(f"knowledge base {kb_id} not found")

            embedding_model = kb_model.embedding_model or "text-embedding-3-small"
            current_count = kb_model.chunk_count or 0
            max_chunks = kb_model.max_chunks

        if max_chunks is not None:
            projected = current_count + len(chunks)
            if projected > max_chunks:
                raise QuotaExceeded(
                    resource=f"kb_{kb_id}_chunks",
                    current=current_count,
                    limit=max_chunks,
                )

        texts = [c.content for c in chunks]
        try:
            embeddings = await get_embeddings(texts, model=embedding_model)
        except Exception as exc:
            logger.warning(f"embedding failed for {len(texts)} chunks, storing without embedding: {exc}")
            embeddings = [None] * len(texts)

        chunk_ids: list[str] = []
        file_totals: dict[str, int] = {}
        async with db_manager.session(uid=uid) as db:
            kb_ref = (
                await db.execute(select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid))
            ).scalar_one_or_none()
            for _i, (chunk, emb) in enumerate(zip(chunks, embeddings, strict=False)):
                new_id = uuid.uuid4().hex
                file_id_val = chunk.metadata.get("file_id") if chunk.metadata else None
                token_count_val = chunk.metadata.get("token_count", 0) if chunk.metadata else 0
                parent_chunk_val = chunk.metadata.get("parent_chunk_id") if chunk.metadata else None
                db.add(
                    ChunkModel(
                        id=new_id,
                        kb_id=kb_id,
                        uid=uid,
                        file_id=file_id_val,
                        parent_chunk_id=parent_chunk_val,
                        chunk_index=chunk.chunk_index,
                        content=chunk.content,
                        embedding=emb,
                        token_count=token_count_val,
                        extra_metadata=chunk.metadata or {},
                        embedding_model=embedding_model,
                        embedding_version=1,
                    )
                )
                chunk_ids.append(new_id)
                if file_id_val:
                    file_totals[file_id_val] = file_totals.get(file_id_val, 0) + 1
                if per_chunk_callback is not None and len(chunk_ids) % 25 == 0:
                    try:
                        await per_chunk_callback(len(chunk_ids))
                        await db.flush()
                    except Exception:
                        pass

            if kb_ref is not None:
                kb_ref.chunk_count = current_count + len(chunk_ids)

            for fid, count in file_totals.items():
                from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile
                from sqlalchemy import update

                await db.execute(
                    update(KnowledgeFile)
                    .where(
                        KnowledgeFile.id == fid,
                        KnowledgeFile.kb_id == kb_id,
                        KnowledgeFile.uid == uid,
                    )
                    .values(chunk_count=KnowledgeFile.chunk_count + count, status="indexed")
                )

        logger.info(f"added {len(chunk_ids)} chunks to kb {kb_id}")
        await invalidate_kb_cache(kb_id)
        return chunk_ids

    async def update_chunk(
        self,
        kb_id: str,
        chunk_id: str,
        *,
        uid: str,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

        async with db_manager.session(uid=uid) as db:
            result = await db.execute(
                select(ChunkModel).where(
                    ChunkModel.id == chunk_id,
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                    ~ChunkModel.is_deleted,
                )
            )
            model = result.scalar_one_or_none()
            if model is None:
                raise ValueError(f"chunk {chunk_id} not found")

            embedding_model = model.embedding_model or "text-embedding-3-small"
            content_changed = content is not None and content != model.content

            if content_changed:
                old_version = model.version or 1
                version_row = ChunkVersionModel(
                    id=uuid.uuid4().hex,
                    chunk_id=chunk_id,
                    kb_id=kb_id,
                    uid=uid,
                    version=old_version,
                    content=model.content,
                    metadata_snapshot=model.extra_metadata or {},
                )
                db.add(version_row)
                model.content = content
                model.version = old_version + 1

            if metadata is not None:
                model.extra_metadata = metadata

        if content_changed and content is not None:
            await self._reembed_single(kb_id, chunk_id, content, uid=uid, embedding_model=embedding_model)

        await invalidate_kb_cache(kb_id)

    async def _reembed_single(
        self,
        kb_id: str,
        chunk_id: str,
        content: str,
        *,
        uid: str,
        embedding_model: str,
    ) -> None:
        from agentportcore.engine.infrastructure.embeddings.service import get_embeddings

        try:
            embeddings = await get_embeddings([content], model=embedding_model)
        except Exception as exc:
            logger.warning(f"update_chunk reembed failed for {chunk_id}: {exc}")
            return

        if not embeddings or embeddings[0] is None:
            return

        async with db_manager.session(uid=uid) as db:
            result = await db.execute(
                select(ChunkModel).where(
                    ChunkModel.id == chunk_id,
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return
            row.embedding = embeddings[0]
            row.embedding_model = embedding_model
            row.embedding_version = (row.embedding_version or 1) + 1

    async def delete_chunk(self, kb_id: str, chunk_id: str, *, uid: str) -> None:
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile

        async with db_manager.session(uid=uid) as db:
            chunk_result = await db.execute(
                select(ChunkModel).where(
                    ChunkModel.id == chunk_id,
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                )
            )
            chunk = chunk_result.scalar_one_or_none()
            if chunk is None:
                raise ValueError(f"chunk {chunk_id} not found")

            await db.execute(
                update(ChunkModel)
                .where(
                    ChunkModel.id == chunk_id,
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                )
                .values(is_deleted=True)
            )

            kb_result = await db.execute(select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid))
            kb_ref = kb_result.scalar_one_or_none()
            if kb_ref is not None and (kb_ref.chunk_count or 0) > 0:
                kb_ref.chunk_count = (kb_ref.chunk_count or 0) - 1

            if chunk.file_id:
                file_result = await db.execute(
                    select(KnowledgeFile).where(
                        KnowledgeFile.id == chunk.file_id,
                        KnowledgeFile.kb_id == kb_id,
                        KnowledgeFile.uid == uid,
                    )
                )
                file_ref = file_result.scalar_one_or_none()
                if file_ref is not None and (file_ref.chunk_count or 0) > 0:
                    file_ref.chunk_count = (file_ref.chunk_count or 0) - 1

        await invalidate_kb_cache(kb_id)

    async def list_chunk_versions(
        self,
        kb_id: str,
        chunk_id: str,
        *,
        uid: str,
    ) -> list[dict[str, Any]]:
        async with db_manager.read_session(uid=uid) as db:
            stmt = (
                select(ChunkVersionModel)
                .where(
                    ChunkVersionModel.chunk_id == chunk_id,
                    ChunkVersionModel.kb_id == kb_id,
                    ChunkVersionModel.uid == uid,
                )
                .order_by(ChunkVersionModel.version.desc())
            )
            rows = (await db.execute(stmt)).scalars().all()
        return [
            {
                "id": r.id,
                "chunk_id": r.chunk_id,
                "version": r.version,
                "content": r.content,
                "metadata_snapshot": r.metadata_snapshot or {},
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]

    async def restore_chunk_version(
        self,
        kb_id: str,
        chunk_id: str,
        version_id: str,
        *,
        uid: str,
    ) -> None:
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

        async with db_manager.session(uid=uid) as db:
            result = await db.execute(
                select(ChunkVersionModel).where(
                    ChunkVersionModel.id == version_id,
                    ChunkVersionModel.chunk_id == chunk_id,
                    ChunkVersionModel.kb_id == kb_id,
                    ChunkVersionModel.uid == uid,
                )
            )
            version_row = result.scalar_one_or_none()
            if version_row is None:
                raise ValueError(f"version {version_id} not found")

            chunk_result = await db.execute(
                select(ChunkModel).where(
                    ChunkModel.id == chunk_id,
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                )
            )
            chunk = chunk_result.scalar_one_or_none()
            if chunk is None:
                raise ValueError(f"chunk {chunk_id} not found")

            old_version = chunk.version or 1
            snapshot = ChunkVersionModel(
                id=uuid.uuid4().hex,
                chunk_id=chunk_id,
                kb_id=kb_id,
                uid=uid,
                version=old_version,
                content=chunk.content,
                metadata_snapshot=chunk.extra_metadata or {},
            )
            db.add(snapshot)

            chunk.content = version_row.content
            chunk.version = old_version + 1

        await invalidate_kb_cache(kb_id)
