from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
from agentportcore.engine.infrastructure.knowledge.evaluations import (
    evaluate_strategy,
    run_strategy_comparison,
    summarize_reports,
)
from agentportcore.engine.infrastructure.knowledge.evaluations.benchmark import (
    BenchmarkQA,
    benchmark_to_test_cases,
    generate_benchmark_from_kb,
)
from agentportcore.engine.infrastructure.knowledge.evaluations.llm_judge import (
    batch_llm_judge,
    summarize_judges,
)
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeBenchmark as BenchmarkModel,
)
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgeEvaluationRun as EvalRunModel,
)


async def generate_and_save_benchmark(
    kb_id: str,
    *,
    uid: str,
    max_questions: int = 50,
    seed: int = 42,
) -> list[BenchmarkQA]:
    benchmark = await generate_benchmark_from_kb(kb_id, max_questions=max_questions, seed=seed)
    if not benchmark:
        return []

    async with db_manager.session(uid=uid) as db:
        for qa in benchmark:
            existing = (
                await db.execute(
                    select(BenchmarkModel).where(
                        BenchmarkModel.id == qa.id,
                        BenchmarkModel.uid == uid,
                    )
                )
            ).scalar_one_or_none()
            if existing:
                continue

            model = BenchmarkModel(
                id=qa.id,
                uid=uid,
                kb_id=kb_id,
                query=qa.query,
                expected_answer=qa.answer,
                expected_chunk_ids=qa.context_chunk_ids,
                expected_keywords=[],
                difficulty=qa.difficulty,
                source_chunk_id=qa.context_chunk_ids[0] if qa.context_chunk_ids else None,
                source_file_id=qa.source_file_id or None,
            )
            db.add(model)

    logger.info(f"generated and saved {len(benchmark)} benchmark cases for kb {kb_id}")
    return benchmark


async def list_benchmarks(
    kb_id: str,
    *,
    uid: str,
    limit: int = 200,
) -> list[dict[str, Any]]:
    async with db_manager.read_session(uid=uid) as db:
        rows = (
            await db.execute(
                select(BenchmarkModel)
                .where(BenchmarkModel.kb_id == kb_id, BenchmarkModel.uid == uid)
                .order_by(BenchmarkModel.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()

    return [
        {
            "id": r.id,
            "query": r.query,
            "expected_answer": r.expected_answer,
            "expected_chunk_ids": r.expected_chunk_ids or [],
            "expected_keywords": r.expected_keywords or [],
            "difficulty": r.difficulty,
            "source_chunk_id": r.source_chunk_id,
            "source_file_id": r.source_file_id,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


async def delete_benchmark(
    benchmark_id: str,
    *,
    uid: str,
) -> None:
    from sqlalchemy import delete

    async with db_manager.session(uid=uid) as db:
        await db.execute(
            delete(BenchmarkModel).where(
                BenchmarkModel.id == benchmark_id,
                BenchmarkModel.uid == uid,
            )
        )


async def run_evaluation(
    kb_ids: list[str],
    *,
    uid: str,
    strategy: str = "hybrid_rerank",
    top_k: int = 10,
    benchmark_id: str | None = None,
    run_llm_judge: bool = False,
    triggered_by: str | None = None,
) -> str:
    run_id = f"eval_{uuid.uuid4().hex[:12]}"

    async with db_manager.session(uid=uid) as db:
        run_model = EvalRunModel(
            id=run_id,
            uid=uid,
            kb_ids=kb_ids,
            strategy=strategy,
            top_k=top_k,
            total_queries=0,
            status="pending",
            triggered_by=triggered_by,
        )
        db.add(run_model)

    try:
        async with db_manager.session(uid=uid) as db:
            run_ref = (
                await db.execute(
                    select(EvalRunModel).where(EvalRunModel.id == run_id, EvalRunModel.uid == uid)
                )
            ).scalar_one_or_none()
            if run_ref is not None:
                run_ref.status = "running"
                run_ref.started_at = datetime.utcnow()

        test_cases = []
        if benchmark_id:
            async with db_manager.read_session(uid=uid) as db:
                benchmark_rows = (
                    await db.execute(
                        select(BenchmarkModel).where(
                            BenchmarkModel.id == benchmark_id,
                            BenchmarkModel.uid == uid,
                        )
                    )
                ).scalars().all()
                test_cases = benchmark_to_test_cases(
                    [
                        BenchmarkQA(
                            id=r.id,
                            query=r.query,
                            answer=r.expected_answer or "",
                            context_chunk_ids=r.expected_chunk_ids or [],
                            source_file_id=r.source_file_id or "",
                            difficulty=r.difficulty,
                        )
                        for r in benchmark_rows
                    ],
                    kb_ids[0] if len(kb_ids) == 1 else kb_ids[0],
                )

        if not test_cases:
            for kid in kb_ids:
                cases = await list_benchmarks(kid, uid=uid, limit=100)
                if cases:
                    for c in cases:
                        if not test_cases or c["query"] not in [tc.query for tc in test_cases]:
                            from agentportcore.engine.infrastructure.knowledge.evaluations import RelevanceTestCase

                            test_cases.append(
                                RelevanceTestCase(
                                    query=c["query"],
                                    kb_ids=[kid],
                                    expected_chunk_ids=c["expected_chunk_ids"],
                                    expected_keywords=c["expected_keywords"],
                                )
                            )

        if not test_cases:
            async with db_manager.session(uid=uid) as db:
                run_ref = (
                    await db.execute(
                        select(EvalRunModel).where(EvalRunModel.id == run_id, EvalRunModel.uid == uid)
                    )
                ).scalar_one_or_none()
                if run_ref is not None:
                    run_ref.status = "failed"
                    run_ref.error_message = "no benchmark test cases found for given kb_ids"
                    run_ref.completed_at = datetime.utcnow()
            return run_id

        adapter = get_knowledge_base_adapter()
        report = await evaluate_strategy(
            adapter,
            test_cases,
            strategy=strategy,
            top_k=top_k,
        )

        llm_fields: dict[str, Any] = {}
        if run_llm_judge:
            try:
                judge_cases: list[dict[str, Any]] = []
                for tc in test_cases[:20]:
                    judge_cases.append(
                        {
                            "query": tc.query,
                            "answer": "",
                            "context": [],
                            "expected_points": tc.expected_keywords[:5],
                        }
                    )
                judge_results = await batch_llm_judge(judge_cases)
                judge_summary = summarize_judges(judge_results)
                if judge_summary:
                    llm_fields = {
                        "llm_judge_avg_overall": judge_summary.get("avg_overall", 0.0),
                        "llm_judge_avg_faithfulness": judge_summary.get("avg_faithfulness", 0.0),
                        "llm_judge_avg_completeness": judge_summary.get("avg_completeness", 0.0),
                        "llm_judge_avg_relevance": judge_summary.get("avg_relevance", 0.0),
                        "llm_judge_avg_groundedness": judge_summary.get("avg_groundedness", 0.0),
                    }
            except Exception as exc:
                logger.warning(f"LLM judge skipped: {exc}")

        async with db_manager.session(uid=uid) as db:
            run_ref = (
                await db.execute(
                    select(EvalRunModel).where(EvalRunModel.id == run_id, EvalRunModel.uid == uid)
                )
            ).scalar_one_or_none()
            if run_ref is not None:
                run_ref.status = "completed"
                run_ref.total_queries = len(test_cases)
                run_ref.hits_at_k = report.hits_at_k
                run_ref.recall_at_k = report.recall_at_k
                run_ref.mrr = report.mrr
                run_ref.ndcg_at_k = report.ndcg_at_k
                run_ref.keyword_recall = report.keyword_recall
                run_ref.avg_latency_ms = report.avg_latency_ms
                run_ref.notes = report.notes
                run_ref.completed_at = datetime.utcnow()
                for k, v in llm_fields.items():
                    setattr(run_ref, k, v)

        logger.info(
            f"evaluation run {run_id} completed: strategy={strategy}, "
            f"mrr={report.mrr}, ndcg@10={report.ndcg_at_k.get(10, 0.0)}"
        )
        return run_id

    except Exception as exc:
        logger.error(f"evaluation run {run_id} failed: {exc}")
        async with db_manager.session(uid=uid) as db:
            run_ref = (
                await db.execute(
                    select(EvalRunModel).where(EvalRunModel.id == run_id, EvalRunModel.uid == uid)
                )
            ).scalar_one_or_none()
            if run_ref is not None:
                run_ref.status = "failed"
                run_ref.error_message = str(exc)[:1000]
                run_ref.completed_at = datetime.utcnow()
        return run_id


async def list_evaluation_runs(
    kb_ids: list[str] | None = None,
    *,
    uid: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    async with db_manager.read_session(uid=uid) as db:
        stmt = (
            select(EvalRunModel)
            .where(EvalRunModel.uid == uid)
            .order_by(EvalRunModel.created_at.desc())
            .limit(limit)
        )
        if kb_ids:
            stmt = stmt.where(EvalRunModel.kb_ids.contains(kb_ids[0]))

        rows = (await db.execute(stmt)).scalars().all()

    return [
        {
            "id": r.id,
            "kb_ids": r.kb_ids or [],
            "strategy": r.strategy,
            "top_k": r.top_k,
            "total_queries": r.total_queries,
            "status": r.status,
            "hits_at_k": r.hits_at_k or {},
            "recall_at_k": r.recall_at_k or {},
            "mrr": r.mrr,
            "ndcg_at_k": r.ndcg_at_k or {},
            "keyword_recall": r.keyword_recall,
            "avg_latency_ms": r.avg_latency_ms,
            "llm_judge_avg_overall": r.llm_judge_avg_overall,
            "error_message": r.error_message,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in rows
    ]


async def get_evaluation_run(run_id: str, *, uid: str) -> dict[str, Any] | None:
    async with db_manager.read_session(uid=uid) as db:
        row = (
            await db.execute(
                select(EvalRunModel).where(EvalRunModel.id == run_id, EvalRunModel.uid == uid)
            )
        ).scalar_one_or_none()

    if row is None:
        return None

    return {
        "id": row.id,
        "kb_ids": row.kb_ids or [],
        "strategy": row.strategy,
        "top_k": row.top_k,
        "total_queries": row.total_queries,
        "status": row.status,
        "hits_at_k": row.hits_at_k or {},
        "recall_at_k": row.recall_at_k or {},
        "mrr": row.mrr,
        "ndcg_at_k": row.ndcg_at_k or {},
        "keyword_recall": row.keyword_recall,
        "avg_latency_ms": row.avg_latency_ms,
        "llm_judge_avg_overall": row.llm_judge_avg_overall,
        "llm_judge_avg_faithfulness": row.llm_judge_avg_faithfulness,
        "llm_judge_avg_completeness": row.llm_judge_avg_completeness,
        "llm_judge_avg_relevance": row.llm_judge_avg_relevance,
        "llm_judge_avg_groundedness": row.llm_judge_avg_groundedness,
        "notes": row.notes or [],
        "error_message": row.error_message,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


async def run_strategy_comparison_saved(
    kb_ids: list[str],
    *,
    uid: str,
    strategies: list[str] | None = None,
    top_k: int = 10,
) -> list[str]:
    runs: list[str] = []
    for s in strategies or ["hybrid_rerank", "hybrid", "vector", "bm25"]:
        rid = await run_evaluation(
            kb_ids,
            uid=uid,
            strategy=s,
            top_k=top_k,
            triggered_by="strategy_comparison",
        )
        runs.append(rid)
    return runs