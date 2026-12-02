from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from agentportcore.engine.infrastructure.knowledge.mappers import file_model_to_domain, kb_model_to_domain
from agentportcore.engine.infrastructure.object_store.uri import is_object_store_uri
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    AppUser,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeBase as KBModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeChunk as ChunkModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeFile as FileModel,
)
from loguru import logger
from sqlalchemy import func, select

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.knowledge_base import (
        KnowledgeBase,
        KnowledgeBaseSpec,
        KnowledgeFile,
    )


class KnowledgeBaseService:
    async def create_kb(self, spec: KnowledgeBaseSpec, *, uid: str) -> KnowledgeBase:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        max_chunks = spec.max_chunks if spec.max_chunks is not None else s.knowledge_max_chunks_per_kb

        async with db_manager.session(uid=uid) as db:
            new_id = uuid.uuid4().hex
            model = KBModel(
                id=new_id,
                uid=uid,
                name=spec.name,
                description=spec.description,
                project_id=spec.project_id,
                classification=spec.classification or "internal",
                chunk_size=spec.chunk_size,
                chunk_overlap=spec.chunk_overlap,
                chunking_strategy=spec.chunking_strategy,
                embedding_model=spec.embedding_model,
                embedding_dim=spec.embedding_dim,
                retrieval_strategy=spec.retrieval_strategy,
                reranker_enabled=spec.reranker_enabled,
                reranker_model=spec.reranker_model,
                bm25_weight=spec.bm25_weight,
                vector_weight=spec.vector_weight,
                rrf_k=spec.rrf_k,
                max_chunks=max_chunks,
                chunk_count=0,
                file_count=0,
                extra_metadata=spec.extra_metadata,
            )
            db.add(model)
            await db.flush()
            tenant_row = await db.execute(select(AppUser.tenant_id).where(AppUser.uid == uid))
            kb_tenant_id = tenant_row.scalar_one_or_none() or "global"
            kb_domain = kb_model_to_domain(model)

        from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

        await get_permission_adapter().grant(
            resource_type="kb",
            resource_id=new_id,
            subject_type="user",
            subject_id=uid,
            role="owner",
            tenant_id=kb_tenant_id,
        )
        return kb_domain

    async def get_kb(self, kb_id: str, *, uid: str) -> KnowledgeBase | None:
        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(
                select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid, ~KBModel.is_deleted)
            )
            model = result.scalar_one_or_none()
            return kb_model_to_domain(model) if model else None

    async def list_kbs(
        self,
        *,
        uid: str,
        project_id: int | None = None,
    ) -> list[KnowledgeBase]:
        from agentportcore.engine.infrastructure.postgres.models import AppUser
        from agentportcore.engine.infrastructure.postgres.permission_adapter import (
            PostgresPermissionAdapter,
            get_permission_adapter,
        )

        async with db_manager.read_session(uid=uid) as db:
            user_row = await db.execute(
                select(AppUser.tenant_id).where(AppUser.uid == uid)
            )
            user_tenant = user_row.scalar_one_or_none() or ""

            stmt = select(KBModel).where(~KBModel.is_deleted)
            if project_id is not None:
                stmt = stmt.where(KBModel.project_id == project_id)
            result = await db.execute(stmt)
            all_kbs = result.scalars().all()
            if not all_kbs:
                return []

            # owner KB 属数据归属判定, 不经过权限端口; 共享/继承可见性统一走 PermissionPort (7.5.4)
            owner_kb_ids = {str(m.id) for m in all_kbs if m.uid == uid}
            candidate_ids = [str(m.id) for m in all_kbs if str(m.id) not in owner_kb_ids]
            shared_ids: set[str] = set()
            if candidate_ids:
                adapter = get_permission_adapter()
                try:
                    user_group_ids = await PostgresPermissionAdapter.resolve_user_group_ids(uid, user_tenant)
                except Exception:
                    user_group_ids = []
                shared_ids = set(
                    await adapter.filter_readable(
                        "kb", candidate_ids, uid, tenant_id=user_tenant, group_ids=user_group_ids
                    )
                )
            readable = owner_kb_ids | shared_ids
            return [kb_model_to_domain(m) for m in all_kbs if str(m.id) in readable]

    async def update_kb(
        self,
        kb_id: str,
        patch: dict[str, Any],
        *,
        uid: str,
    ) -> KnowledgeBase:
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

        allowed_fields = {
            "name",
            "description",
            "classification",
            "chunk_size",
            "chunk_overlap",
            "chunking_strategy",
            "embedding_model",
            "embedding_dim",
            "retrieval_strategy",
            "reranker_enabled",
            "reranker_model",
            "bm25_weight",
            "vector_weight",
            "rrf_k",
            "max_chunks",
            "extra_metadata",
        }

        from agentportcore.engine.infrastructure.authz.risk_profile import CLASSIFICATIONS
        if "classification" in patch:
            value = patch["classification"]
            patch["classification"] = value if value in CLASSIFICATIONS else "internal"

        triggered_reindex = False
        old_embedding_model: str | None = None

        async with db_manager.session(uid=uid) as db:
            result = await db.execute(
                select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid, ~KBModel.is_deleted)
            )
            model = result.scalar_one_or_none()
            if model is None:
                raise ValueError(f"knowledge base {kb_id} not found")

            if "embedding_model" in patch and patch["embedding_model"] != model.embedding_model:
                old_embedding_model = model.embedding_model
                triggered_reindex = True

            for field_name in allowed_fields:
                if field_name in patch:
                    setattr(model, field_name, patch[field_name])

            await db.flush()

        if triggered_reindex and old_embedding_model is not None:
            from agentportcore.engine.infrastructure.knowledge.reindex import submit_reindex

            try:
                await submit_reindex(
                    kb_id=kb_id,
                    uid=uid,
                    new_embedding_model=patch["embedding_model"],
                )
                logger.info(
                    f"Auto-submitted reindex for kb {kb_id}: "
                    f"embedding_model {old_embedding_model} -> {patch['embedding_model']}"
                )
            except Exception as exc:
                logger.warning(f"Failed to auto-submit reindex for kb {kb_id}: {exc}")

        await invalidate_kb_cache(kb_id)
        return kb_model_to_domain(model)

    async def delete_kb(self, kb_id: str, *, uid: str, hard: bool = False) -> None:
        minio_keys_to_delete: list[str] = []

        async with db_manager.session(uid=uid) as db:
            result = await db.execute(
                select(KBModel).where(KBModel.id == kb_id, KBModel.uid == uid, ~KBModel.is_deleted)
            )
            model = result.scalar_one_or_none()
            if model is None:
                raise ValueError(f"knowledge base {kb_id} not found")

            if hard:
                from sqlalchemy import delete

                file_rows = (
                    (await db.execute(select(FileModel.source_path).where(FileModel.kb_id == kb_id))).all()
                )
                for row in file_rows:
                    sp = row[0] or ""
                    if is_object_store_uri(sp):
                        key = sp.split("/", 2)[-1] if "://" in sp else sp
                        minio_keys_to_delete.append(key)

                await db.execute(delete(ChunkModel).where(ChunkModel.kb_id == kb_id))
                await db.execute(delete(FileModel).where(FileModel.kb_id == kb_id))
                await db.delete(model)
            else:
                from sqlalchemy import update

                model.is_deleted = True
                await db.execute(update(ChunkModel).where(ChunkModel.kb_id == kb_id).values(is_deleted=True))
                await db.execute(update(FileModel).where(FileModel.kb_id == kb_id).values(status="deleted"))

        if minio_keys_to_delete:
            try:
                from agentportcore.engine.infrastructure.object_store.factory import get_object_store

                store = get_object_store()
                for key in minio_keys_to_delete:
                    try:
                        await store.delete(key)
                    except Exception as exc:
                        logger.warning(f"minio delete failed for {key}: {exc}")
            except Exception as exc:
                logger.warning(f"bulk minio cleanup failed: {exc}")

        try:
            from agentportcore.engine.infrastructure.knowledge.vector.factory import get_vector_store

            store = get_vector_store()
            await store.soft_delete_by_kb("knowledge_chunks", kb_id)
        except Exception:
            pass

        try:
            from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

            await invalidate_kb_cache(kb_id)
        except Exception:
            pass

        try:
            from agentportcore.engine.infrastructure.knowledge.graph.service import purge_graph_for_kb

            await purge_graph_for_kb(kb_id=kb_id, uid=uid)
        except Exception as exc:
            logger.warning(f"purge graph for kb {kb_id} failed: {exc}")

    async def get_stats(self, *, uid: str) -> dict[str, int]:

        async with db_manager.read_session(uid=uid) as db:
            kb_result = await db.execute(
                select(func.count(KBModel.id)).where(KBModel.uid == uid, ~KBModel.is_deleted)
            )
            kb_count = kb_result.scalar() or 0

            chunk_result = await db.execute(
                select(func.count(ChunkModel.id)).where(ChunkModel.uid == uid, ~ChunkModel.is_deleted)
            )
            total_chunks = chunk_result.scalar() or 0

            file_result = await db.execute(select(func.count(FileModel.id)).where(FileModel.uid == uid))
            total_files = file_result.scalar() or 0

        return {
            "kb_count": int(kb_count),
            "total_chunks": int(total_chunks),
            "total_files": int(total_files),
        }

    async def find_file_by_hash(
        self,
        *,
        kb_id: str,
        uid: str,
        file_path: str,
    ) -> KnowledgeFile | None:
        import hashlib
        import os

        if not os.path.isfile(file_path):
            return None

        hasher = hashlib.sha256()
        try:
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    hasher.update(chunk)
        except Exception:
            return None

        content_hash = hasher.hexdigest()
        async with db_manager.read_session(uid=uid) as db:
            result = await db.execute(
                select(FileModel).where(
                    FileModel.kb_id == kb_id,
                    FileModel.uid == uid,
                    FileModel.content_hash == content_hash,
                )
            )
            model = result.scalar_one_or_none()
            if model is None:
                return None
            return file_model_to_domain(model)

    async def reembed_batch(
        self,
        kb_id: str,
        chunks: list[dict[str, Any]],
        *,
        uid: str,
        embedding_model: str,
    ) -> list[str]:
        from agentportcore.engine.infrastructure.embeddings.service import get_embeddings

        texts = [c["content"] for c in chunks]
        try:
            embeddings = await get_embeddings(texts, model=embedding_model)
        except Exception as exc:
            logger.warning(f"reembed embedding failed: {exc}")
            embeddings = [None] * len(texts)

        async with db_manager.session(uid=uid) as db:
            for chunk, emb in zip(chunks, embeddings, strict=False):
                chunk_id = chunk.get("chunk_id")
                if not chunk_id:
                    continue
                stmt = select(ChunkModel).where(
                    ChunkModel.id == chunk_id,
                    ChunkModel.kb_id == kb_id,
                    ChunkModel.uid == uid,
                )
                result = await db.execute(stmt)
                row = result.scalar_one_or_none()
                if row is None:
                    continue
                if emb is not None:
                    row.embedding = emb
                row.embedding_model = embedding_model
                row.embedding_version = (row.embedding_version or 1) + 1
        return [c.get("chunk_id", "") for c in chunks]

    def _detect_content_type(self, filename: str) -> str:
        ext_map = {
            ".pdf": "pdf",
            ".docx": "docx",
            ".doc": "doc",
            ".md": "markdown",
            ".markdown": "markdown",
            ".txt": "text",
            ".html": "html",
            ".htm": "html",
            ".csv": "csv",
            ".json": "json",
            ".jsonl": "jsonl",
        }
        _, ext = filename.rsplit(".", 1) if "." in filename else ("", "")
        return ext_map.get(f".{ext.lower()}", "text")
