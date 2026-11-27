from __future__ import annotations

import contextlib
import uuid
from typing import TYPE_CHECKING

from agentportcore.engine.domain.ports.knowledge_base import QuotaExceeded
from agentportcore.engine.infrastructure.knowledge.mappers import file_model_to_domain, file_version_model_to_domain
from agentportcore.engine.infrastructure.object_store.uri import is_object_store_uri
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeBase as KBModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeChunk as ChunkModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeFile as FileModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeFileVersion as FileVersionModel,
)
from loguru import logger
from sqlalchemy import select, update

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.knowledge_base import KnowledgeFile, KnowledgeFileVersion


class KnowledgeFileService:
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
        import os

        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

        s = get_settings()

        size = file_size
        c_hash = content_hash
        is_object_store = is_object_store_uri(file_path)

        if not is_object_store and (size is None or c_hash is None):
            try:
                if os.path.isfile(file_path):
                    size = os.path.getsize(file_path)
                    if c_hash is None:
                        import hashlib

                        hasher = hashlib.sha256()
                        with open(file_path, "rb") as f:
                            for chunk in iter(lambda: f.read(8192), b""):
                                hasher.update(chunk)
                        c_hash = hasher.hexdigest()
            except Exception:
                pass

        resolved_filename = filename or (
            os.path.basename(file_path) if not is_object_store else file_path.rsplit("/", 1)[-1]
        )
        detected_ct = content_type or self._detect_content_type(resolved_filename)

        async with db_manager.session(uid=uid) as db:
            kb_result = await db.execute(
                select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid, ~KBModel.is_deleted)
            )
            kb_model = kb_result.scalar_one_or_none()
            if kb_model is None:
                raise ValueError(f"knowledge base {kb_id} not found")

            current_file_count = kb_model.file_count or 0
            if current_file_count + 1 > s.knowledge_max_files_per_kb:
                raise QuotaExceeded(
                    resource=f"kb_{kb_id}_files",
                    current=current_file_count,
                    limit=s.knowledge_max_files_per_kb,
                )

            await self._enforce_tenant_storage_quota(db, kb_model.tenant_id or "global", size or 0)

            new_id = uuid.uuid4().hex
            model = FileModel(
                id=new_id,
                kb_id=kb_id,
                uid=uid,
                filename=resolved_filename,
                source_path=file_path,
                content_type=detected_ct,
                mime_type=mime_type,
                thumbnail_url=thumbnail_url,
                content_hash=c_hash,
                file_size=size,
                parent_id=parent_id,
                token_count=token_count,
                status="parsing",
            )
            db.add(model)
            kb_model.file_count = current_file_count + 1
            await db.flush()
            await invalidate_kb_cache(kb_id)
            return file_model_to_domain(model)

    async def _enforce_tenant_storage_quota(self, db, tenant_id: str, incoming_bytes: int) -> None:
        """7.13: kb 文档写入前强校验租户 max_storage_mb, 超限 fail-close."""
        if not incoming_bytes:
            return
        from sqlalchemy import func

        from agentportcore.engine.domain.stable.services.quota_enforcer import (
            QuotaExceededError,
            check_max_storage_mb,
        )
        from agentportcore.engine.infrastructure.postgres.tenant_repository import (
            tenant_repository,
        )

        tenant = await tenant_repository.get_by_id(tenant_id)
        if tenant is None:
            return
        sum_result = await db.execute(
            select(func.coalesce(func.sum(FileModel.file_size), 0))
            .join(KBModel, FileModel.kb_id == KBModel.id)
            .where(KBModel.tenant_id == tenant_id)
        )
        current_total = sum_result.scalar() or 0
        reason = check_max_storage_mb(tenant, current_total + incoming_bytes)
        if reason:
            raise QuotaExceededError(reason)

    async def list_files(self, kb_id: str, *, uid: str) -> list[KnowledgeFile]:
        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(
                select(FileModel)
                .where(
                    FileModel.kb_id == kb_id,
                    FileModel.uid == uid,
                    FileModel.status != "deleted",
                )
                .order_by(FileModel.created_at.desc())
            )
            return [file_model_to_domain(m) for m in result.scalars().all()]

    async def delete_file(self, kb_id: str, file_id: str, *, uid: str) -> None:
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel2
        from sqlalchemy import select

        async with db_manager.session(uid=uid) as db:
            from sqlalchemy import update

            file_result = await db.execute(
                select(FileModel).where(FileModel.id == file_id, FileModel.kb_id == kb_id, FileModel.uid == uid)
            )
            file_model = file_result.scalar_one_or_none()
            if file_model is None:
                raise ValueError(f"file {file_id} not found")

            all_file_chunk_ids = [
                r[0]
                for r in (
                    await db.execute(
                        select(ChunkModel2.id).where(
                            ChunkModel2.file_id == file_id,
                            ChunkModel2.uid == uid,
                        )
                    )
                ).all()
            ]
            active_chunk_ids = [
                r[0]
                for r in (
                    await db.execute(
                        select(ChunkModel2.id).where(
                            ChunkModel2.file_id == file_id,
                            ChunkModel2.uid == uid,
                            not ChunkModel2.is_deleted,
                        )
                    )
                ).all()
            ]

            file_model.status = "deleted"

            await db.execute(
                update(ChunkModel)
                .where(
                    ChunkModel.file_id == file_id,
                    ChunkModel.uid == uid,
                )
                .values(is_deleted=True)
            )

            kb_result = await db.execute(select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid))
            kb_ref = kb_result.scalar_one_or_none()
            if kb_ref is not None:
                if all_file_chunk_ids:
                    kb_ref.chunk_count = max((kb_ref.chunk_count or 0) - len(all_file_chunk_ids), 0)
                kb_ref.file_count = max((kb_ref.file_count or 0) - 1, 0)

        try:
            from agentportcore.engine.infrastructure.knowledge.vector.factory import get_vector_store

            store = get_vector_store()
            if active_chunk_ids:
                await store.delete_by_ids("knowledge_chunks", active_chunk_ids)
        except Exception:
            pass

        try:
            from agentportcore.engine.infrastructure.object_store.factory import get_object_store

            if file_model.source_path and (
                is_object_store_uri(file_model.source_path)
            ):
                store = get_object_store()
                key = file_model.source_path.split("/", 2)[-1] if "://" in file_model.source_path else file_model.source_path
                await store.delete(key)
        except Exception:
            pass

        try:
            from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

            await invalidate_kb_cache(kb_id)
        except Exception:
            pass

    async def snapshot_file_version(
        self,
        kb_id: str,
        file_id: str,
        *,
        uid: str,
    ) -> KnowledgeFileVersion:
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel

        async with db_manager.session(uid=uid) as db:
            file_result = await db.execute(
                select(FileModel).where(FileModel.id == file_id, FileModel.kb_id == kb_id, FileModel.uid == uid)
            )
            file_model = file_result.scalar_one_or_none()
            if file_model is None:
                raise ValueError(f"file {file_id} not found")

            chunk_result = await db.execute(
                select(ChunkModel.id).where(
                    ChunkModel.file_id == file_id,
                    ~ChunkModel.is_deleted,
                )
            )
            current_chunk_ids = [r[0] for r in chunk_result.all()]

            version = file_model.version or 1

            from agentportcore.engine.config.settings import get_settings

            _s = get_settings()

            snapshot = FileVersionModel(
                id=uuid.uuid4().hex,
                file_id=file_id,
                kb_id=kb_id,
                uid=uid,
                version=version,
                content_hash=file_model.content_hash,
                file_size=file_model.file_size,
                chunk_count=file_model.chunk_count,
                status=file_model.status,
                snapshot={
                    "filename": file_model.filename,
                    "content_type": file_model.content_type,
                    "parser_config": file_model.parser_config,
                    "parent_id": file_model.parent_id,
                    "is_folder": file_model.is_folder,
                    "chunk_ids": current_chunk_ids,
                    "embedding_model": _s.knowledge_default_embedding_model,
                    "embedding_dim": _s.knowledge_default_embedding_dim,
                },
            )
            db.add(snapshot)
            await db.flush()
            return file_version_model_to_domain(snapshot)

    async def list_file_versions(
        self,
        kb_id: str,
        file_id: str,
        *,
        uid: str,
    ) -> list[KnowledgeFileVersion]:
        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(
                select(FileVersionModel)
                .where(
                    FileVersionModel.file_id == file_id, FileVersionModel.kb_id == kb_id, FileVersionModel.uid == uid
                )
                .order_by(FileVersionModel.version.desc())
            )
            return [file_version_model_to_domain(m) for m in result.scalars().all()]

    async def rollback_file(
        self,
        kb_id: str,
        file_id: str,
        target_version: int,
        *,
        uid: str,
    ) -> KnowledgeFile:
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel

        async with db_manager.session(uid=uid) as db:
            file_result = await db.execute(
                select(FileModel).where(FileModel.id == file_id, FileModel.kb_id == kb_id, FileModel.uid == uid)
            )
            file_model = file_result.scalar_one_or_none()
            if file_model is None:
                raise ValueError(f"file {file_id} not found")

            snap_result = await db.execute(
                select(FileVersionModel).where(
                    FileVersionModel.file_id == file_id,
                    FileVersionModel.kb_id == kb_id,
                    FileVersionModel.uid == uid,
                    FileVersionModel.version == target_version,
                )
            )
            snapshot = snap_result.scalar_one_or_none()
            if snapshot is None:
                raise ValueError(f"file version {target_version} not found for {file_id}")

            current_version = file_model.version or 1
            rollback_snapshot = FileVersionModel(
                id=uuid.uuid4().hex,
                file_id=file_id,
                kb_id=kb_id,
                uid=uid,
                version=current_version + 1,
                content_hash=file_model.content_hash,
                file_size=file_model.file_size,
                chunk_count=file_model.chunk_count,
                status=file_model.status,
                snapshot={
                    "filename": file_model.filename,
                    "content_type": file_model.content_type,
                    "parser_config": file_model.parser_config,
                    "parent_id": file_model.parent_id,
                    "is_folder": file_model.is_folder,
                    "rollback_from": target_version,
                    "chunk_ids": [
                        r[0]
                        for r in (
                            await db.execute(
                                select(ChunkModel.id).where(
                                    ChunkModel.file_id == file_id,
                                    ChunkModel.uid == uid,
                                    ~ChunkModel.is_deleted,
                                )
                            )
                        ).all()
                    ],
                },
            )
            db.add(rollback_snapshot)

            snap_data = snapshot.snapshot or {}
            file_model.filename = snap_data.get("filename", file_model.filename)
            file_model.content_type = snap_data.get("content_type", file_model.content_type)
            file_model.parser_config = snap_data.get("parser_config", file_model.parser_config)
            file_model.parent_id = snap_data.get("parent_id", file_model.parent_id)
            file_model.is_folder = snap_data.get("is_folder", file_model.is_folder) or False
            file_model.status = "parsing"
            file_model.content_hash = snapshot.content_hash
            file_model.file_size = snapshot.file_size
            file_model.chunk_count = 0
            file_model.version = current_version + 1

            chunk_ids_to_restore = snap_data.get("chunk_ids", [])
            if chunk_ids_to_restore:
                await db.execute(
                    update(ChunkModel)
                    .where(ChunkModel.file_id == file_id)
                    .where(ChunkModel.uid == uid)
                    .where(~ChunkModel.is_deleted)
                    .values(is_deleted=True)
                )
                await db.execute(
                    update(ChunkModel).where(ChunkModel.id.in_(chunk_ids_to_restore)).values(is_deleted=False)
                )
                file_model.chunk_count = len(chunk_ids_to_restore)
            else:
                await db.execute(update(ChunkModel).where(ChunkModel.file_id == file_id).values(is_deleted=True))
                file_model.chunk_count = 0

            await db.flush()

            from agentportcore.engine.config.settings import get_settings

            _s = get_settings()
            snap_embedding_model = snap_data.get("embedding_model", _s.knowledge_default_embedding_model)
            current_embedding_model = _s.knowledge_default_embedding_model
            if snap_embedding_model != current_embedding_model:
                try:
                    import asyncio as _aio

                    from agentportcore.engine.infrastructure.knowledge.reindex import submit_reindex

                    _aio.create_task(submit_reindex(kb_id=kb_id, uid=uid, new_embedding_model=None))
                    logger.info(
                        f"rollback file {file_id}: embedding model changed from "
                        f"{snap_embedding_model} to {current_embedding_model}, reindex queued"
                    )
                except Exception as exc:
                    logger.warning(f"rollback reindex deferred for {file_id}: {exc}")

            from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

            with contextlib.suppress(Exception):
                await invalidate_kb_cache(kb_id)

            logger.info(f"rolled back file {file_id} to version {target_version} (new version={file_model.version})")
            return file_model_to_domain(file_model)
