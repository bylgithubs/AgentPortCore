from __future__ import annotations

import asyncio
import random
import uuid as _uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger


@dataclass
class IngestTask:
    id: str
    kb_id: str
    uid: str
    file_path: str
    file_name: str | None = None
    chunking_strategy: str | None = None
    status: str = "pending"
    file_id: str | None = None
    chunks_written: int = 0
    error_message: str | None = None
    parent_id: str | None = None
    retry_count: int = 0
    progress_percent: int = 0
    priority: int = 0
    extra_metadata: dict[str, Any] = field(default_factory=dict)


def _get_concurrency() -> int:
    from agentportcore.engine.config.settings import get_settings

    return get_settings().knowledge_ingest_concurrency


def _get_max_retry() -> int:
    from agentportcore.engine.config.settings import get_settings

    return get_settings().knowledge_ingest_max_retry


def _get_lock_timeout_seconds() -> int:
    from agentportcore.engine.config.settings import get_settings

    return get_settings().knowledge_ingest_lock_timeout_seconds


@traced("ingest.submit", attr_keys=("kb_id", "uid",))
async def submit_ingest(
    *,
    kb_id: str,
    uid: str,
    file_path: str,
    file_name: str | None = None,
    chunking_strategy: str | None = None,
    parent_id: str | None = None,
    priority: int = 0,
) -> IngestTask:
    from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

    adapter = get_knowledge_base_adapter()
    try:
        existing_file = await adapter.find_file_by_hash(kb_id=kb_id, uid=uid, file_path=file_path)
        if existing_file is not None:
            task = IngestTask(
                id=f"dedup_{existing_file.id}",
                kb_id=kb_id,
                uid=uid,
                file_path=file_path,
                file_name=file_name,
                status="completed",
                file_id=existing_file.id,
                chunks_written=existing_file.chunk_count,
            )
            return task
    except Exception:
        pass

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask

    task_id = _uuid.uuid4().hex
    async with db_manager.session() as db:
        row = KnowledgeIngestTask(
            id=task_id,
            kb_id=kb_id,
            uid=uid,
            file_path=file_path,
            file_name=file_name,
            chunking_strategy=chunking_strategy,
            status="pending",
            parent_id=parent_id,
            priority=priority,
        )
        db.add(row)
        await db.flush()

    task = IngestTask(
        id=task_id,
        kb_id=kb_id,
        uid=uid,
        file_path=file_path,
        file_name=file_name,
        chunking_strategy=chunking_strategy,
        parent_id=parent_id,
    )

    safe_create_task(_run_task(task), name=f'ingest_{task.id}')
    return task


async def get_ingest_task(task_id: str) -> IngestTask | None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask

    async with db_manager.read_session() as db:
        row = await db.get(KnowledgeIngestTask, task_id)
        if row is None:
            return None
        return _row_to_task(row)


async def list_ingest_tasks(
    *,
    kb_id: str | None = None,
    uid: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[IngestTask]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask
    from sqlalchemy import select

    stmt = select(KnowledgeIngestTask)
    if kb_id:
        stmt = stmt.where(KnowledgeIngestTask.kb_id == kb_id)
    if uid:
        stmt = stmt.where(KnowledgeIngestTask.uid == uid)
    if status:
        stmt = stmt.where(KnowledgeIngestTask.status == status)
    stmt = stmt.order_by(KnowledgeIngestTask.created_at.desc()).limit(limit)

    async with db_manager.read_session() as db:
        rows = (await db.execute(stmt)).scalars().all()
    return [_row_to_task(r) for r in rows]


async def _persist_status(
    task_id: str,
    *,
    status: str,
    file_id: str | None = None,
    chunks_written: int | None = None,
    error_message: str | None = None,
    retry_count: int | None = None,
    progress_percent: int | None = None,
    lock_owner: str | None = None,
    lock_expires_at: datetime | None = None,
    clear_lock: bool = False,
) -> None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask

    async with db_manager.session() as db:
        row = await db.get(KnowledgeIngestTask, task_id)
        if row is None:
            return
        row.status = status
        if file_id is not None:
            row.file_id = file_id
        if chunks_written is not None:
            row.chunks_written = chunks_written
        if error_message is not None:
            row.error_message = error_message
        if retry_count is not None:
            row.retry_count = retry_count
        if progress_percent is not None:
            row.progress_percent = progress_percent
        if clear_lock:
            row.lock_owner = None
            row.lock_expires_at = None
        elif lock_owner is not None:
            row.lock_owner = lock_owner
            row.lock_expires_at = lock_expires_at
        await db.flush()


async def _redis_lock_acquire(task_id: str, worker_id: str, timeout_seconds: int) -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.knowledge.cache import get_cache

        s = get_settings()
        if not s.redis_url or not s.knowledge_ingest_use_redis_lock:
            return False
        cache = get_cache()
        key = f"agentportcore:ingest_lock:{task_id}"
        acquired = await cache.set(key, worker_id, ttl=timeout_seconds, nx=True)
        return bool(acquired)
    except Exception:
        return False


async def _redis_lock_release(task_id: str, worker_id: str) -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.knowledge.cache import get_cache

        s = get_settings()
        if not s.redis_url or not s.knowledge_ingest_use_redis_lock:
            return False
        cache = get_cache()
        key = f"agentportcore:ingest_lock:{task_id}"
        current = await cache.get(key)
        if current == worker_id:
            await cache.delete(key)
            return True
    except Exception:
        pass
    return False


async def _try_acquire_lock(task_id: str, worker_id: str, timeout_seconds: int) -> bool:
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()

    if s.knowledge_ingest_use_redis_lock and await _redis_lock_acquire(task_id, worker_id, timeout_seconds):
        return True

    from datetime import datetime, timedelta

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask
    from sqlalchemy import update

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=timeout_seconds)

    async with db_manager.session() as db:
        row = await db.get(KnowledgeIngestTask, task_id)
        if row is None:
            return False
        if row.lock_owner is not None and row.lock_expires_at is not None and row.lock_expires_at > now:
            return False
        stmt = (
            update(KnowledgeIngestTask)
            .where(KnowledgeIngestTask.id == task_id)
            .where((KnowledgeIngestTask.lock_owner.is_(None)) | (KnowledgeIngestTask.lock_expires_at < now))
            .values(lock_owner=worker_id, lock_expires_at=expires_at)
        )
        result = await db.execute(stmt)
        return result.rowcount > 0


@traced("ingest.execute", attr_keys=("task_id",))
async def execute_ingest_task(task_id: str) -> IngestTask | None:
    task = await get_ingest_task(task_id)
    if task is None:
        return None
    await _run_task(task)
    return await get_ingest_task(task_id)


@traced("ingest.recover_pending")
async def recover_pending_tasks() -> int:
    from datetime import datetime

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask
    from sqlalchemy import select

    recovered = 0
    now = datetime.now(UTC)

    async with db_manager.session() as db:
        running_stmt = select(KnowledgeIngestTask).where(
            KnowledgeIngestTask.status == "running",
        )
        running_rows = (await db.execute(running_stmt)).scalars().all()
        for row in running_rows:
            row.status = "pending"
            row.lock_owner = None
            row.lock_expires_at = None
            row.error_message = (
                f"Task recovered from crash (was running, now reset to pending). "
                f"Previous error: {row.error_message or 'n/a'}"
            )
            recovered += 1

        async_locked_stmt = select(KnowledgeIngestTask).where(
            KnowledgeIngestTask.lock_owner.isnot(None),
            KnowledgeIngestTask.lock_expires_at < now,
        )
        expired_locks = (await db.execute(async_locked_stmt)).scalars().all()
        for row in expired_locks:
            row.lock_owner = None
            row.lock_expires_at = None
            if row.status == "running":
                row.status = "pending"
                recovered += 1

        await db.flush()

        pending_stmt = (
            select(KnowledgeIngestTask)
            .where(
                KnowledgeIngestTask.status.in_(["pending", "failed"]),
            )
            .order_by(
                KnowledgeIngestTask.priority.desc(),
                KnowledgeIngestTask.created_at.asc(),
            )
        )
        pending_rows = (await db.execute(pending_stmt)).scalars().all()

    for row in pending_rows:
        if row.retry_count >= _get_max_retry():
            continue
        task = _row_to_task(row)
        safe_create_task(_run_task(task), name=f'ingest_{task.id}')
        recovered += 1
        if recovered >= _get_concurrency() * 2:
            break

    if recovered > 0:
        logger.info(f"Ingest queue recovered {recovered} tasks from DB")
    return recovered


@traced("ingest._run_task")
async def _run_task(task: IngestTask) -> None:
    concurrency = _get_concurrency()
    sem = asyncio.Semaphore(concurrency)
    worker_id = f"worker-{_uuid.uuid4().hex[:8]}"
    lock_timeout = _get_lock_timeout_seconds()

    async with sem:
        acquired = await _try_acquire_lock(task.id, worker_id, lock_timeout)
        if not acquired:
            logger.debug(f"Ingest task {task.id} already locked by another worker, skipping")
            return

        try:
            await _persist_status(task.id, status="running", lock_owner=worker_id, clear_lock=False)
            try:
                await _update_file_status(task, "parsing")

                from agentportcore.engine.infrastructure.knowledge.ingest import FileIngestor

                result = await FileIngestor().ingest(
                    kb_id=task.kb_id,
                    uid=task.uid,
                    file_path=task.file_path,
                    file_name=task.file_name,
                    chunking_strategy=task.chunking_strategy,
                    parent_id=task.parent_id,
                    progress_callback=lambda p: _persist_status(task.id, status="running", progress_percent=p),
                per_chunk_callback=lambda c: _persist_status(task.id, status="running", chunks_written=c),
                )

                if result.error:
                    new_retry = task.retry_count + 1
                    final_status = "failed" if new_retry >= _get_max_retry() else "pending"
                    await _persist_status(
                        task.id,
                        status=final_status,
                        error_message=result.error,
                        retry_count=new_retry,
                        clear_lock=True,
                    )
                    await _update_file_status(task, "error", error_msg=result.error)
                    if final_status == "pending":
                        base_delay = 2 ** min(new_retry, 4)
                        delay = base_delay + random.uniform(0, base_delay * 0.5)
                        logger.warning(
                            f"Ingest task {task.id} will retry (attempt {new_retry}/{_get_max_retry()}) "
                            f"in {delay:.1f}s: {result.error}"
                        )
                        safe_create_task(_delayed_retry(task, delay), name=f'retry_{task.id}')
                else:
                    file_status = result.file_status if result.file_status in ("indexed", "skipped") else "indexed"
                    await _persist_status(
                        task.id,
                        status="completed",
                        file_id=result.file_id,
                        chunks_written=result.chunks_written,
                        progress_percent=100,
                        clear_lock=True,
                    )
                    await _update_file_status(task, file_status)
            except Exception as exc:
                logger.error(f"Ingest task {task.id} failed: {exc}")
                new_retry = task.retry_count + 1
                final_status = "failed" if new_retry >= _get_max_retry() else "pending"
                await _persist_status(
                    task.id,
                    status=final_status,
                    error_message=str(exc),
                    retry_count=new_retry,
                    clear_lock=True,
                )
                await _update_file_status(task, "error", error_msg=str(exc))
                if final_status == "pending":
                    base_delay = 2 ** min(new_retry, 4)
                    delay = base_delay + random.uniform(0, base_delay * 0.5)
                    safe_create_task(_delayed_retry(task, delay), name=f'retry_{task.id}')
        finally:
            await _redis_lock_release(task.id, worker_id)


async def _update_file_status(task: IngestTask, status: str, error_msg: str | None = None) -> None:
    if not task.file_id:
        return
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile

        async with db_manager.session() as db:
            row = await db.get(KnowledgeFile, task.file_id)
            if row is None:
                return
            row.status = status
            if error_msg is not None:
                row.error_message = error_msg
            await db.flush()
    except Exception as exc:
        logger.debug(f"failed to update file {task.file_id} status to {status}: {exc}")


async def _delayed_retry(task: IngestTask, delay: int) -> None:
    await asyncio.sleep(delay)
    refreshed = await get_ingest_task(task.id)
    if refreshed and refreshed.status == "pending":
        await _run_task(refreshed)


def _row_to_task(row: Any) -> IngestTask:
    return IngestTask(
        id=row.id,
        kb_id=row.kb_id,
        uid=row.uid,
        file_path=row.file_path,
        file_name=row.file_name,
        chunking_strategy=row.chunking_strategy,
        status=row.status,
        file_id=row.file_id,
        chunks_written=row.chunks_written or 0,
        error_message=row.error_message,
        parent_id=row.parent_id,
        retry_count=row.retry_count or 0,
        progress_percent=getattr(row, "progress_percent", 0) or 0,
    )


@traced("ingest.retry", attr_keys=("task_id",))
async def retry_ingest_task(task_id: str) -> IngestTask | None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask

    async with db_manager.session() as db:
        row = await db.get(KnowledgeIngestTask, task_id)
        if row is None:
            return None
        if row.status in {"completed", "cancelled", "running"}:
            if row.status != "running":
                logger.warning(
                    f"Cannot retry task {task_id} in status={row.status}; "
                    f"only failed/pending tasks are retryable"
                )
            return _row_to_task(row)

        row.status = "pending"
        row.error_message = None
        row.progress_percent = 0
        row.retry_count = (row.retry_count or 0) + 1
        row.lock_owner = None
        row.lock_expires_at = None
        await db.flush()
        refreshed = _row_to_task(row)

    safe_create_task(_run_task(refreshed))
    logger.info(f"Retried ingest task {task_id}")
    return refreshed


@traced("ingest.cancel", attr_keys=("task_id",))
async def cancel_ingest_task(task_id: str) -> IngestTask | None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeIngestTask

    async with db_manager.session() as db:
        row = await db.get(KnowledgeIngestTask, task_id)
        if row is None:
            return None
        if row.status in {"completed", "cancelled"}:
            return _row_to_task(row)

        row.status = "cancelled"
        row.error_message = "Cancelled by user"
        row.lock_owner = None
        row.lock_expires_at = None
        await db.flush()
        logger.info(f"Cancelled ingest task {task_id}")
        return _row_to_task(row)
