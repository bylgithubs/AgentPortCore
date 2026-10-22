from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


async def run_eval(args: argparse.Namespace) -> int:
    os.environ.setdefault("AGENTHEXCORE_ENV", args.env or "dev")

    from loguru import logger

    logger.info(f"=== RAGAS-Style Evaluation ===")
    logger.info(f"  KB: {args.kb_id}")
    logger.info(f"  Strategy: {args.strategy}")
    logger.info(f"  Top-K: {args.top_k}")
    logger.info(f"  LLM Judge: {args.llm_judge}")
    logger.info(f"  Deterministic: {args.deterministic}")

    from agentportcore.engine.infrastructure.knowledge.evaluations.service import (
        generate_and_save_benchmark,
        run_evaluation,
        list_benchmarks,
    )

    uid = args.uid or "eval-user"
    benchmark = await generate_and_save_benchmark(
        args.kb_id,
        uid=uid,
        max_questions=args.max_questions,
        seed=args.seed,
    )
    if not benchmark:
        logger.error("No benchmark QA generated. KB may be empty or has no chunks.")
        return 1

    logger.info(f"Generated {len(benchmark)} benchmark QA pairs")

    from agentportcore.engine.infrastructure.knowledge.evaluations import (
        RelevanceTestCase,
        evaluate_strategy,
    )
    from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter

    adapter = get_knowledge_base_adapter()

    test_cases = [
        RelevanceTestCase(
            query=b.query,
            kb_ids=[args.kb_id],
            expected_chunk_ids=b.context_chunk_ids,
            expected_keywords=[b.answer[:20]] if b.answer else [],
        )
        for b in benchmark
    ]

    report = await evaluate_strategy(
        adapter,
        test_cases,
        strategy=args.strategy,
        top_k=args.top_k,
    )

    summary = {
        "strategy": report.strategy,
        "total_queries": report.total_queries,
        "hits@1": report.hits_at_k.get(1, 0.0),
        "hits@3": report.hits_at_k.get(3, 0.0),
        "hits@5": report.hits_at_k.get(5, 0.0),
        "hits@10": report.hits_at_k.get(10, 0.0),
        "recall@10": report.recall_at_k.get(10, 0.0),
        "mrr": report.mrr,
        "ndcg@10": report.ndcg_at_k.get(10, 0.0),
        "keyword_recall": report.keyword_recall,
        "avg_latency_ms": report.avg_latency_ms,
    }

    logger.info(f"--- Deterministic Retrieval Metrics ---")
    for k, v in summary.items():
        logger.info(f"  {k}: {v}")

    if args.deterministic:
        from agentportcore.engine.infrastructure.knowledge.evaluations.deterministic import (
            evaluate_deterministic,
            summarize_deterministic,
        )

        all_det: list[dict[str, float]] = []
        for b, tc in zip(benchmark, test_cases, strict=False):
            results = await adapter.search(
                kb_ids=tc.kb_ids,
                query=tc.query,
                uid=uid,
                top_k=args.top_k,
                retrieval_strategy=args.strategy,
            )
            det = evaluate_deterministic(
                query=b.query,
                answer="",
                expected_answer=b.answer,
                retrieved_chunks=[getattr(r, "content", "") or "" for r in results],
                expected_chunk_ids=b.context_chunk_ids,
                retrieved_chunk_ids=[getattr(r, "chunk_id", "") or "" for r in results],
                expected_keywords=tc.expected_keywords,
            )
            all_det.append(det)

        det_summary = summarize_deterministic(all_det)
        logger.info(f"--- RAGAS-Style Deterministic Metrics ---")
        for k, v in det_summary.items():
            logger.info(f"  {k}: {v}")
        summary.update(det_summary)

    if args.llm_judge:
        from agentportcore.engine.infrastructure.knowledge.evaluations.llm_judge import (
            batch_llm_judge,
            summarize_judges,
        )

        llm_cases = []
        for b, tc in zip(benchmark[: args.llm_judge_sample], test_cases[: args.llm_judge_sample], strict=False):
            results = await adapter.search(
                kb_ids=tc.kb_ids,
                query=tc.query,
                uid=uid,
                top_k=args.top_k,
                retrieval_strategy=args.strategy,
            )
            llm_cases.append(
                {
                    "query": b.query,
                    "answer": b.answer,
                    "context": results,
                }
            )

        logger.info(f"Running LLM judge on {len(llm_cases)} samples...")
        judges = await batch_llm_judge(llm_cases)
        judge_summary = summarize_judges(judges)
        logger.info(f"--- LLM-as-Judge Metrics ---")
        for k, v in judge_summary.items():
            logger.info(f"  {k}: {v}")
        summary.update(judge_summary)

    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        with open(args.output, "w") as f:
            json.dump(summary, f, indent=2, default=str)
        logger.info(f"Results written to {args.output}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="RAGAS-Style RAG Quality Evaluation")
    parser.add_argument("--kb-id", required=True, help="Knowledge base ID to evaluate")
    parser.add_argument("--uid", default="eval-user", help="User ID")
    parser.add_argument("--strategy", default="hybrid_rerank", help="Retrieval strategy")
    parser.add_argument("--top-k", type=int, default=10, help="Top-K for retrieval")
    parser.add_argument("--max-questions", type=int, default=30, help="Max benchmark QA pairs")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    parser.add_argument("--env", default="dev", help="Environment")
    parser.add_argument("--output", default=None, help="Output JSON path")
    parser.add_argument("--deterministic", action="store_true", default=True, help="Run deterministic metrics")
    parser.add_argument("--no-deterministic", dest="deterministic", action="store_false")
    parser.add_argument("--llm-judge", action="store_true", default=False, help="Run LLM-as-judge")
    parser.add_argument("--llm-judge-sample", type=int, default=10, help="Sample size for LLM judge")

    args = parser.parse_args()
    return asyncio.run(run_eval(args))


if __name__ == "__main__":
    sys.exit(main())
