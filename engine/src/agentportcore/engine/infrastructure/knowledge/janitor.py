from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from loguru import logger

from agentportcore.engine.infrastructure.object_store.uri import is_object_store_uri


async def orphan_cleanup_loop(
    interval_seconds: int = 3600,
    grace_days: int = 7,
) -> None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase as KBModel
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeFile as FileModel
    from sqlalchemy import delete, func, select

    cutoff = datetime.now(UTC) - timedelta(days=grace_days)
    first_run = True

    while True:
        try:
            if not first_run:
                await asyncio.sleep(interval_seconds)
            first_run = False

            async with db_manager.session() as db:
                result = await db.execute(
                    select(FileModel).where(FileModel.status == "deleted"),
                )
                rows = result.scalars().all()
                if not rows:
                    continue

                minio_keys: list[tuple[str, str]] = []
                hard_delete_ids: list[str] = []
                affected_kb_ids: set[str] = set()

                for row in rows:
                    if row.updated_at and row.updated_at > cutoff:
                        continue
                    affected_kb_ids.add(row.kb_id)
                    sp = row.source_path or ""
                    if is_object_store_uri(sp):
                        key = sp.split("/", 2)[-1] if "://" in sp else sp
                        minio_keys.append((row.id, key))
                    hard_delete_ids.append(row.id)

                if minio_keys:
                    from agentportcore.engine.infrastructure.object_store.factory import get_object_store

                    store = get_object_store()
                    for fid, key in minio_keys:
                        try:
                            await store.delete(key)
                        except Exception as exc:
                            logger.warning(f"orphan object_store delete failed for file {fid} key={key}: {exc}")

                if hard_delete_ids:
                    await db.execute(delete(FileModel).where(FileModel.id.in_(hard_delete_ids)))
                    await db.flush()
                    logger.info(f"janitor: hard-deleted {len(hard_delete_ids)} orphan file rows")

                if affected_kb_ids:
                    for kid in affected_kb_ids:
                        count_result = await db.execute(
                            select(func.count(FileModel.id)).where(
                                FileModel.kb_id == kid,
                                FileModel.status != "deleted",
                            )
                        )
                        actual_count = count_result.scalar() or 0
                        kb = await db.get(KBModel, kid)
                        if kb is not None and (kb.file_count or 0) != actual_count:
                            kb.file_count = actual_count
                    await db.flush()

        except Exception as exc:
            logger.warning(f"orphan_cleanup_loop error: {exc}")