from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

from loguru import logger
from sqlalchemy import text


async def analyze_orphans() -> dict[str, int]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    report: dict[str, int] = {}

    async with db_manager.session() as db:
        r = await db.execute(
            text(
                "SELECT COUNT(*) FROM knowledge_chunks c "
                "LEFT JOIN knowledge_bases kb "
                "ON c.kb_id = kb.id AND c.uid = kb.uid "
                "WHERE kb.id IS NULL"
            )
        )
        report["orphan_chunks_kb"] = r.scalar() or 0

        r = await db.execute(
            text(
                "SELECT COUNT(*) FROM knowledge_chunks c "
                "LEFT JOIN knowledge_files f "
                "ON c.file_id = f.id "
                "WHERE c.file_id IS NOT NULL AND f.id IS NULL"
            )
        )
        report["orphan_chunks_file"] = r.scalar() or 0

        r = await db.execute(
            text(
                "SELECT COUNT(*) FROM knowledge_graph_relations r "
                "LEFT JOIN knowledge_graph_entities e1 "
                "ON r.source_entity_id = e1.id "
                "LEFT JOIN knowledge_graph_entities e2 "
                "ON r.target_entity_id = e2.id "
                "WHERE e1.id IS NULL OR e2.id IS NULL"
            )
        )
        report["orphan_relations"] = r.scalar() or 0

        r = await db.execute(
            text(
                "SELECT COUNT(*) FROM knowledge_graph_entities e "
                "LEFT JOIN knowledge_bases kb "
                "ON e.uid = kb.uid "
                "WHERE kb.id IS NULL"
            )
        )
        report["orphan_entities"] = r.scalar() or 0

        r = await db.execute(
            text(
                "SELECT COUNT(*) FROM knowledge_graph_relations r "
                "LEFT JOIN knowledge_bases kb "
                "ON r.uid = kb.uid "
                "WHERE kb.id IS NULL"
            )
        )
        report["orphan_relations_kb"] = r.scalar() or 0

    return report


async def cleanup_orphans(*, dry_run: bool = True) -> dict[str, int]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    report = await analyze_orphans()

    if dry_run:
        logger.info(f"[dry-run] orphan analysis: {report}")
        return report

    deleted: dict[str, int] = {}

    async with db_manager.session() as db:
        r = await db.execute(
            text(
                "DELETE FROM knowledge_chunks c "
                "USING knowledge_bases kb "
                "WHERE c.kb_id = kb.id AND c.uid != kb.uid "
                "RETURNING c.id"
            )
        )
        deleted["chunks_uid_mismatch"] = len(r.fetchall())

        r = await db.execute(
            text(
                "DELETE FROM knowledge_chunks c "
                "USING (SELECT id FROM knowledge_bases) kb "
                "WHERE c.kb_id NOT IN (SELECT id FROM knowledge_bases) "
                "RETURNING c.id"
            )
        )
        deleted["chunks_kb_gone"] = len(r.fetchall())

        r = await db.execute(
            text(
                "DELETE FROM knowledge_chunks c "
                "USING (SELECT id FROM knowledge_files) f "
                "WHERE c.file_id IS NOT NULL "
                "AND c.file_id NOT IN (SELECT id FROM knowledge_files) "
                "RETURNING c.id"
            )
        )
        deleted["chunks_file_gone"] = len(r.fetchall())

        r = await db.execute(
            text(
                "DELETE FROM knowledge_graph_relations r "
                "WHERE r.source_entity_id NOT IN "
                "(SELECT id FROM knowledge_graph_entities) "
                "OR r.target_entity_id NOT IN "
                "(SELECT id FROM knowledge_graph_entities) "
                "RETURNING r.id"
            )
        )
        deleted["relations_entity_gone"] = len(r.fetchall())

        r = await db.execute(
            text(
                "DELETE FROM knowledge_graph_relations r "
                "WHERE r.uid NOT IN (SELECT uid FROM knowledge_bases) "
                "RETURNING r.id"
            )
        )
        deleted["relations_kb_gone"] = len(r.fetchall())

        r = await db.execute(
            text(
                "DELETE FROM knowledge_graph_entities e "
                "WHERE e.uid NOT IN (SELECT uid FROM knowledge_bases) "
                "RETURNING e.id"
            )
        )
        deleted["entities_kb_gone"] = len(r.fetchall())

        await db.flush()

    logger.info(f"orphan cleanup done: {deleted}")
    return deleted


async def detect_duplicate_chunks(kb_id: str) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    report: dict[str, Any] = {"kb_id": kb_id, "duplicate_groups": [], "total_duplicates": 0}

    async with db_manager.read_session() as db:
        r = await db.execute(
            text(
                "SELECT id, content FROM knowledge_chunks "
                "WHERE kb_id = :kb_id AND is_deleted = FALSE "
                "ORDER BY created_at DESC"
            ),
            {"kb_id": kb_id},
        )
        rows = r.fetchall()

    seen: dict[str, list[str]] = {}
    for chunk_id, content in rows:
        key = hashlib.sha256((content or "").encode("utf-8")).hexdigest()
        seen.setdefault(key, []).append(str(chunk_id))

    for key, ids in seen.items():
        if len(ids) > 1:
            report["duplicate_groups"].append({"hash": key, "chunk_ids": ids})
            report["total_duplicates"] += len(ids) - 1

    return report


async def merge_duplicate_chunks(kb_id: str, *, dry_run: bool = True) -> dict[str, Any]:
    report = await detect_duplicate_chunks(kb_id)
    if report["total_duplicates"] == 0:
        return {"kb_id": kb_id, "merged": 0}

    if dry_run:
        return report

    from agentportcore.engine.infrastructure.postgres.database import db_manager

    merged = 0
    async with db_manager.session() as db:
        for grp in report["duplicate_groups"]:
            ids = grp["chunk_ids"]
            keep, *dupes = ids
            if not dupes:
                continue
            await db.execute(
                text("UPDATE knowledge_chunks SET is_deleted = TRUE WHERE id = ANY(:ids)"),
                {"ids": dupes},
            )
            merged += len(dupes)
        await db.flush()

    logger.info(f"merged {merged} duplicate chunks for kb {kb_id}")
    return {"kb_id": kb_id, "merged": merged}


async def compute_freshness_scores(kb_id: str) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    report: dict[str, Any] = {"kb_id": kb_id, "scored": 0, "stale_count": 0}

    async with db_manager.read_session() as db:
        r = await db.execute(
            text(
                "SELECT id, created_at, updated_at, COALESCE(updated_at, created_at) AS last_accessed_at "
                "FROM knowledge_chunks "
                "WHERE kb_id = :kb_id AND is_deleted = FALSE"
            ),
            {"kb_id": kb_id},
        )
        rows = r.fetchall()

    now = time.time()
    scored = 0
    stale = 0
    total_freshness = 0.0
    for _chunk_id, created_at, updated_at, last_accessed_at in rows:
        last = max(
            updated_at.timestamp() if updated_at else 0,
            created_at.timestamp() if created_at else 0,
            last_accessed_at.timestamp() if last_accessed_at else 0,
        )
        age_days = (now - last) / 86400.0 if last else 365.0
        freshness = round(1.0 / (1.0 + age_days / 30.0), 4)
        total_freshness += freshness
        if age_days > 180:
            stale += 1
        scored += 1

    report["scored"] = scored
    report["stale_count"] = stale
    report["avg_freshness"] = round(total_freshness / scored, 4) if scored else 0.0
    return report


def apply_temporal_rerank(
    results: list[Any],
    *,
    weight: float = 0.3,
    max_age_days: float = 365.0,
) -> list[Any]:
    now = time.time()

    def _freshness(r: Any) -> float:
        ts = None
        for attr in ("updated_at", "created_at", "last_accessed_at"):
            v = getattr(r, attr, None)
            if v is not None:
                ts = v
                break
        if ts is None:
            return 0.5
        try:
            age_days = (now - ts.timestamp()) / 86400.0
        except Exception:
            return 0.5
        return max(0.1, 1.0 - min(age_days, max_age_days) / max_age_days)

    for r in results:
        base = getattr(r, "final_score", None) or getattr(r, "rrf_score", 0.0) or 0.0
        r.final_score = round(base * (1 - weight) + base * _freshness(r) * weight, 4)

    return sorted(results, key=lambda x: getattr(x, "final_score", 0.0), reverse=True)


def apply_authority_rerank(
    results: list[Any],
    *,
    authority_weight: float = 0.3,
    source_boost: dict[str, float] | None = None,
) -> list[Any]:
    default_sources = source_boost or {
        "pdf": 1.0,
        "docx": 0.95,
        "md": 0.9,
        "html": 0.75,
        "txt": 0.7,
    }

    for r in results:
        base = getattr(r, "final_score", None) or getattr(r, "rrf_score", 0.0) or 0.0
        metadata = getattr(r, "metadata", None) or {}
        source_ext = str(metadata.get("file_ext", "") or metadata.get("source_type", "")).lower().lstrip(".")
        boost = default_sources.get(source_ext, 0.8)
        authority = metadata.get("authority_score") or 1.0
        combined = boost * authority
        r.final_score = round(base * (1 - authority_weight) + base * combined * authority_weight, 4)

    return sorted(results, key=lambda x: getattr(x, "final_score", 0.0), reverse=True)


async def run_governance_pipeline(kb_id: str, *, dry_run: bool = True) -> dict[str, Any]:
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    pipeline: dict[str, Any] = {"kb_id": kb_id}

    pipeline["orphan"] = await analyze_orphans()
    pipeline["duplicates"] = await detect_duplicate_chunks(kb_id)
    pipeline["freshness"] = await compute_freshness_scores(kb_id)

    if not dry_run:
        cleaned = await cleanup_orphans(dry_run=False)
        pipeline["orphan_cleaned"] = cleaned

        merged = await merge_duplicate_chunks(kb_id, dry_run=False)
        pipeline["duplicates_merged"] = merged

    if settings.knowledge_eval_enabled:
        pipeline["note"] = "evaluation_enabled: set up RelevanceTestCase suite for full eval"

    return pipeline


async def governance_loop(
    interval_seconds: int = 7200,
    *,
    auto_dedup: bool = True,
    auto_freshness: bool = True,
    stale_days: int = 180,
) -> None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase as KBModel
    from sqlalchemy import select

    first_run = True

    while True:
        try:
            if not first_run:
                await asyncio.sleep(interval_seconds)
            first_run = False

            async with db_manager.session() as db:
                result = await db.execute(select(KBModel))
                kbs = result.scalars().all()

            if not kbs:
                continue

            for kb in kbs:
                kb_id = kb.id

                orphan_report = await analyze_orphans()
                dedup_report = await detect_duplicate_chunks(kb_id) if auto_dedup else {"total_duplicates": 0}
                freshness_report = await compute_freshness_scores(kb_id) if auto_freshness else {"stale_count": 0}

                actions: list[str] = []

                if orphan_report:
                    actions.append(
                        f"orphan: kb_chunks={orphan_report.get('orphan_chunks_kb', 0)}, "
                        f"file_chunks={orphan_report.get('orphan_chunks_file', 0)}, "
                        f"entities={orphan_report.get('orphan_entities', 0)}, "
                        f"relations={orphan_report.get('orphan_relations', 0)}"
                    )

                if auto_dedup and dedup_report.get("total_duplicates", 0) > 0:
                    merged = await merge_duplicate_chunks(kb_id, dry_run=False)
                    actions.append(f"dedup: merged={merged.get('merged', 0)} duplicates")

                if auto_freshness and freshness_report.get("stale_count", 0) > 0:
                    actions.append(
                        f"freshness: stale={freshness_report.get('stale_count', 0)}, "
                        f"avg={freshness_report.get('avg_freshness', 0.0)}"
                    )

                if actions:
                    logger.info(f"[governance_loop] KB {kb_id}: " + "; ".join(actions))

        except Exception as exc:
            logger.warning(f"governance_loop error: {exc}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Knowledge governance tool")
    parser.add_argument("--apply", action="store_true", help="Actually apply changes (default dry-run)")
    parser.add_argument("--kb-id", type=str, required=False, help="KB ID scope for dedup/freshness")
    args = parser.parse_args()

    async def _run():
        if args.kb_id:
            result = await run_governance_pipeline(args.kb_id, dry_run=not args.apply)
        else:
            result = await cleanup_orphans(dry_run=not args.apply)
            for _k, _v in result.items():
                pass

    asyncio.run(_run())
