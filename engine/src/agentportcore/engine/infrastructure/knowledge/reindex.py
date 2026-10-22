from __future__ import annotations

import asyncio
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeReindexTask


async def _persist_task(task_id: str, **updates: Any) -> None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeReindexTask

    async with db_manager.session() as db:
        task = await db.get(KnowledgeReindexTask, task_id)
        if task is None:
            return
        for key, value in updates.items():
            setattr(task, key, value)


async def _load_task_row(task_id: str) -> KnowledgeReindexTask | None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeReindexTask

    async with db_manager.read_session() as db:
        return await db.get(KnowledgeReindexTask, task_id)


async def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "task_id": row.id,
        "kb_id": row.kb_id,
        "uid": row.uid,
        "old_model": row.old_model,
        "new_model": row.new_model,
        "status": row.status,
        "total_chunks": row.total_chunks,
        "processed_chunks": row.processed_chunks,
        "failed_chunks": row.failed_chunks,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "error": row.error_message,
    }


async def submit_reindex(
    *,
    kb_id: str,
    uid: str,
    new_embedding_model: str | None = None,
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase, KnowledgeReindexTask

    async with db_manager.session() as db:
        kb = await db.get(KnowledgeBase, kb_id)
        if kb is None:
            raise ValueError(f"knowledge base {kb_id} not found")
        old_model = kb.embedding_model
        target_model = new_embedding_model or old_model
        if new_embedding_model and new_embedding_model != old_model:
            kb.embedding_model = new_embedding_model

        task_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        task_row = KnowledgeReindexTask(
            id=task_id,
            kb_id=kb_id,
            uid=uid,
            old_model=old_model,
            new_model=target_model,
            status="PENDING",
            total_chunks=0,
            processed_chunks=0,
            failed_chunks=0,
            error_message=None,
            started_at=now,
            finished_at=None,
            created_at=now,
        )
        db.add(task_row)

    safe_create_task(_run_reindex(task_id, kb_id, uid, target_model, old_model), name=f'reindex_{task_id}')
    return {"task_id": task_id, "kb_id": kb_id, "status": "PENDING"}


async def get_reindex_status(task_id: str) -> dict[str, Any] | None:
    row = await _load_task_row(task_id)
    if row is None:
        return None
    result = await _row_to_dict(row)
    if result["total_chunks"] > 0:
        result["progress_pct"] = round(result["processed_chunks"] / result["total_chunks"] * 100, 1)
    else:
        result["progress_pct"] = 0.0
    return result


async def _run_reindex(task_id: str, kb_id: str, uid: str, target_model: str, old_model: str) -> None:
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeChunk
    from sqlalchemy import select

    settings = get_settings()
    await _persist_task(task_id, status="RUNNING")

    rows: list[Any] = []
    async with db_manager.read_session() as db:
        result = await db.execute(
            select(KnowledgeChunk.id, KnowledgeChunk.content).where(
                KnowledgeChunk.kb_id == kb_id, ~KnowledgeChunk.is_deleted
            )
        )
        rows = list(result.all())

    if not rows:
        await _persist_task(
            task_id,
            status="SUCCESS",
            total_chunks=0,
            processed_chunks=0,
            finished_at=datetime.now(UTC),
        )
        logger.info(f"No chunks to reindex for kb {kb_id}")
        return

    await _persist_task(task_id, total_chunks=len(rows))

    batch_size = settings.knowledge_reindex_batch_size
    failed = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        try:
            from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

            adapter = get_knowledge_base_adapter()
            chunk_inputs = [
                {
                    "content": content,
                    "metadata": {"reindex": True, "from_model": old_model},
                    "chunk_index": None,
                }
                for _, content in batch
            ]
            await adapter.reembed_batch(kb_id, chunk_inputs, uid=uid, embedding_model=target_model)

            ids_in_batch = [cid for cid, _ in batch]
            async with db_manager.session() as db2:
                await db2.execute(
                    KnowledgeChunk.__table__.update()
                    .where(KnowledgeChunk.id.in_(ids_in_batch))
                    .values(
                        embedding_model=target_model,
                        embedding_version=(KnowledgeChunk.embedding_version or 1) + 1,
                    )
                )
        except Exception as exc:
            logger.error(f"Reindex batch failed for kb {kb_id}: {exc}")
            failed += len(batch)
            await _persist_task(
                task_id,
                error_message=str(exc)[:1024],
            )

        processed = min(i + batch_size, len(rows))
        await _persist_task(
            task_id,
            processed_chunks=processed,
            failed_chunks=failed,
        )

    final_status = "SUCCESS" if failed == 0 else ("PARTIAL" if failed < len(rows) else "FAILED")
    logger.info(
        f"Reindex complete for kb {kb_id}: {len(rows) - failed}/{len(rows)} chunks, model {old_model} -> {target_model}"
    )
    await _persist_task(
        task_id,
        status=final_status,
        finished_at=datetime.now(UTC),
    )

    try:
        from agentportcore.engine.infrastructure.knowledge.cache import invalidate_kb_cache

        await invalidate_kb_cache(kb_id)
    except Exception as exc:
        logger.debug(f"Cache invalidation after reindex failed for {kb_id}: {exc}")
