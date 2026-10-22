from __future__ import annotations

import asyncio
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
import contextlib

from loguru import logger


async def init_knowledge_extensions() -> None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    async with db_manager.session() as db:
        from sqlalchemy import text

        try:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await db.flush()
            logger.info("pgvector extension ensured")
        except Exception as exc:
            logger.warning(f"pgvector extension init skipped: {exc}")

        try:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS pg_search"))
            await db.flush()
            logger.info("pg_search (ParadeDB hybrid BM25 + full-text) extension ensured")
        except Exception as exc:
            logger.info(f"pg_search extension not available, falling back to ts_rank_cd: {exc}")

        try:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await db.flush()
            logger.info("pg_trgm extension ensured")
        except Exception as exc:
            logger.info(f"pg_trgm extension not available: {exc}")

        try:
            from agentportcore.engine.infrastructure.knowledge.vector.pgvector_store import PgVectorStore

            store = PgVectorStore()
            await store.ensure_index("knowledge_chunks", index_type="hnsw")
            logger.info("pgvector HNSW index ensured")
        except Exception as exc:
            logger.warning(f"pgvector HNSW index creation skipped: {exc}")

        try:
            await db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_bm25 "
                    "ON knowledge_chunks USING bm25 (content, kb_id)"
                )
            )
            logger.info("pg_search BM25 index ensured on knowledge_chunks")
        except Exception as exc:
            logger.info(f"pg_search BM25 index creation skipped (non-fatal): {exc}")

        try:
            await db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_content_tsvector_en "
                    "ON knowledge_chunks USING GIN (to_tsvector('english', content))"
                )
            )
            logger.info("tsvector GIN index ensured")
        except Exception as exc:
            logger.info(f"tsvector GIN index skipped: {exc}")

        try:
            await db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_content_trgm "
                    "ON knowledge_chunks USING GIN (content gin_trgm_ops)"
                )
            )
            logger.info("pg_trgm GIN index ensured")
        except Exception as exc:
            logger.info(f"pg_trgm GIN index skipped: {exc}")

        with contextlib.suppress(Exception):
            await db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_kb_uid_deleted "
                    "ON knowledge_chunks (kb_id, uid, is_deleted)"
                )
            )

        with contextlib.suppress(Exception):
            await db.execute(
                text("CREATE INDEX IF NOT EXISTS idx_knowledge_files_kb_status ON knowledge_files (kb_id, status)")
            )

        with contextlib.suppress(Exception):
            await db.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS uq_kge_uid_name ON knowledge_graph_entities (uid, name)")
            )

        with contextlib.suppress(Exception):
            await db.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_kgr_composite "
                    "ON knowledge_graph_relations "
                    "(uid, source_entity_id, target_entity_id, relation_type)"
                )
            )

        for _col, _ddl in [
            ("max_chunks", "ALTER TABLE knowledge_bases ADD COLUMN IF NOT EXISTS max_chunks INTEGER"),
            (
                "chunk_count",
                "ALTER TABLE knowledge_bases ADD COLUMN IF NOT EXISTS chunk_count INTEGER NOT NULL DEFAULT 0",
            ),
            (
                "file_count",
                "ALTER TABLE knowledge_bases ADD COLUMN IF NOT EXISTS file_count INTEGER NOT NULL DEFAULT 0",
            ),
        ]:
            with contextlib.suppress(Exception):
                await db.execute(text(_ddl))

        for _col, _ddl in [
            ("version", "ALTER TABLE knowledge_files ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1"),
            (
                "graph_built",
                "ALTER TABLE knowledge_files ADD COLUMN IF NOT EXISTS graph_built BOOLEAN NOT NULL DEFAULT FALSE",
            ),
        ]:
            with contextlib.suppress(Exception):
                await db.execute(text(_ddl))

        try:
            await db.execute(
                text(
                    """
                CREATE TABLE IF NOT EXISTS knowledge_file_versions (
                    id VARCHAR(64) PRIMARY KEY,
                    file_id VARCHAR(64) NOT NULL,
                    kb_id VARCHAR(64) NOT NULL,
                    uid VARCHAR(64) NOT NULL,
                    version INTEGER NOT NULL,
                    content_hash VARCHAR(64),
                    file_size INTEGER,
                    chunk_count INTEGER,
                    status VARCHAR(32),
                    snapshot JSONB NOT NULL DEFAULT '{}',
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
                )
            )
            await db.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_knowledge_file_versions_file ON knowledge_file_versions (file_id, version)"
                )
            )
        except Exception:
            pass

    try:
        from agentportcore.engine.config.settings import get_settings as _gs

        if _gs().knowledge_reranker_backend != "none":
            safe_create_task(_warmup_reranker(), name='warmup_reranker')
    except Exception:
        safe_create_task(_warmup_reranker(), name='warmup_reranker')

    try:
        from agentportcore.engine.infrastructure.knowledge.ingest_queue import recover_pending_tasks

        safe_create_task(recover_pending_tasks(), name='recover_pending_tasks')
        safe_create_task(_ingest_queue_worker(), name='ingest_queue_worker')
    except Exception as exc:
        logger.debug(f"Ingest queue recovery deferred: {exc}")

    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        if s.auto_knowledge_graph_build:
            safe_create_task(_graph_build_dispatcher(), name='graph_build_dispatcher')
            logger.info("Auto Graph Build dispatcher started (background)")
    except Exception as exc:
        logger.debug(f"Graph build dispatcher start deferred: {exc}")

    try:
        from agentportcore.engine.infrastructure.knowledge.janitor import orphan_cleanup_loop

        from agentportcore.engine.config.settings import get_settings as _gs2

        _s2 = _gs2()
        safe_create_task(
            orphan_cleanup_loop(
                interval_seconds=_s2.knowledge_janitor_interval_seconds,
                grace_days=_s2.knowledge_soft_delete_grace_days,
            ),
            name='orphan_cleanup',
        )
        logger.info(
            f"Knowledge orphan cleanup janitor started: "
            f"interval={_s2.knowledge_janitor_interval_seconds}s, "
            f"grace={_s2.knowledge_soft_delete_grace_days}d"
        )
    except Exception as exc:
        logger.debug(f"Orphan cleanup janitor deferred: {exc}")

    try:
        from agentportcore.engine.config.settings import get_settings as _gs3

        _s3 = _gs3()
        if _s3.knowledge_governance_enabled:
            from agentportcore.engine.infrastructure.knowledge.maintenance import governance_loop

            safe_create_task(
                governance_loop(
                    interval_seconds=_s3.knowledge_governance_interval_seconds,
                    auto_dedup=_s3.knowledge_auto_dedup_enabled,
                    auto_freshness=_s3.knowledge_auto_freshness_enabled,
                    stale_days=_s3.knowledge_stale_chunk_days,
                ),
                name='knowledge_governance',
            )
            logger.info(
                f"Knowledge governance loop started: "
                f"interval={_s3.knowledge_governance_interval_seconds}s, "
                f"dedup={_s3.knowledge_auto_dedup_enabled}, "
                f"freshness={_s3.knowledge_auto_freshness_enabled}"
            )
    except Exception as exc:
        logger.debug(f"Knowledge governance loop deferred: {exc}")


async def _ingest_queue_worker() -> None:
    import asyncio as _aio
    from datetime import UTC, datetime

    while True:
        try:
            from agentportcore.engine.infrastructure.knowledge.ingest_queue import _run_task
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask
            from sqlalchemy import select

            async with db_manager.session() as db:
                now = datetime.now(UTC).replace(tzinfo=None)

                running_rows = (
                    (
                        await db.execute(
                            select(KnowledgeIngestTask).where(
                                KnowledgeIngestTask.status == "running",
                                (KnowledgeIngestTask.lock_expires_at < now)
                                | (KnowledgeIngestTask.lock_expires_at.is_(None)),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for row in running_rows:
                    row.status = "pending"
                    row.lock_owner = None
                    row.lock_expires_at = None
                    row.error_message = (
                        f"Task recovered from crash (stuck in running). Previous error: {row.error_message or 'n/a'}"
                    )

                pending_rows = (
                    (
                        await db.execute(
                            select(KnowledgeIngestTask)
                            .where(KnowledgeIngestTask.status == "pending")
                            .order_by(KnowledgeIngestTask.created_at.asc())
                            .limit(5)
                        )
                    )
                    .scalars()
                    .all()
                )

                await db.flush()

            for row in pending_rows:
                from agentportcore.engine.infrastructure.knowledge.ingest_queue import _row_to_task

                task = _row_to_task(row)
                _aio.create_task(_run_task(task))

        except Exception as exc:
            logger.debug(f"Ingest queue worker cycle error: {exc}")

        await _aio.sleep(30)


async def _graph_build_dispatcher() -> None:
    import asyncio as _aio

    while True:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            from sqlalchemy import text

            async with db_manager.session() as db:
                result = await db.execute(
                    text(
                        "SELECT kf.id, kf.uid, kf.kb_id, kf.filename, kf.source_path "
                        "FROM knowledge_files kf "
                        "WHERE kf.status = 'indexed' "
                        "AND kf.graph_built = FALSE "
                        "AND kf.source_path IS NOT NULL "
                        "ORDER BY kf.created_at ASC "
                        "LIMIT 10"
                    )
                )
                pending = result.fetchall()

            for row in pending:
                file_id, uid, kb_id, filename, source_path = row
                try:
                    await _process_graph_for_file(uid, kb_id, file_id, source_path)
                except Exception as exc:
                    logger.error(f"Graph build failed for {filename}: {exc}")
        except Exception as exc:
            logger.debug(f"Graph build dispatcher cycle error: {exc}")

        await _aio.sleep(60)


async def _process_graph_for_file(uid: str, kb_id: str, file_id: str, file_path: str) -> None:
    from agentportcore.engine.infrastructure.knowledge.graph.retriever import extract_and_store_graph
    from agentportcore.engine.infrastructure.knowledge.parsers.registry import ParserRegistry
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from sqlalchemy import text

    parser = ParserRegistry.get().get_by_file(file_path)
    if not parser:
        async with db_manager.session() as db:
            await db.execute(
                text("UPDATE knowledge_files SET graph_built = TRUE WHERE id = :fid"),
                {"fid": file_id},
            )
            await db.flush()
        return

    text_content = await parser.parse(file_path)
    if not text_content.strip():
        async with db_manager.session() as db:
            await db.execute(
                text("UPDATE knowledge_files SET graph_built = TRUE WHERE id = :fid"),
                {"fid": file_id},
            )
            await db.flush()
        return

    result = await extract_and_store_graph(uid, text_content, kb_id=kb_id)
    logger.info(
        f"Graph auto-build for {file_path}: {result.get('entities_count', 0)} entities, "
        f"{result.get('relations_count', 0)} relations"
    )
    entity_ids = result.get("entity_ids", [])

    async with db_manager.session() as db:
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk as ChunkModel
        from sqlalchemy import select

        if entity_ids:
            chunks_result = await db.execute(select(ChunkModel).where(ChunkModel.file_id == file_id))
            for chunk in chunks_result.scalars().all():
                meta = chunk.extra_metadata or {}
                existing = set(meta.get("graph_entity_ids", []) or [])
                existing.update(entity_ids)
                meta["graph_entity_ids"] = list(existing)
                chunk.extra_metadata = meta
            await db.flush()

        await db.execute(
            text("UPDATE knowledge_files SET graph_built = TRUE WHERE id = :fid"),
            {"fid": file_id},
        )
        await db.flush()


async def _warmup_reranker() -> None:
    try:
        from agentportcore.engine.infrastructure.rerankers.factory import LocalBgeReranker

        reranker = LocalBgeReranker()
        available = await reranker._ensure_loaded()
        if available:
            logger.info("BGE Reranker pre-loaded (background warmup)")
        else:
            logger.info("BGE Reranker warmup skipped (dependencies unavailable)")
    except Exception as exc:
        logger.debug(f"BGE Reranker warmup deferred: {exc}")