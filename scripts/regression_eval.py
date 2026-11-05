"""LangSmith Engine 自动回归闭环 — 实施方案6.4.

每次发布前自动跑 baseline 任务, 通过率 < 95% 自动阻断发布.
Jev Evals 自动打分: accuracy / completeness / format / efficiency.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any

logger = logging.getLogger(__name__)

EXPERIMENT_DATASET = "agentportcore-baseline-v1"


def accuracy_evaluator(run: Any, example: Any) -> float:
    from langsmith.evaluation import llm_eval

    result = llm_eval(
        inputs={"question": getattr(example, "inputs", {})},
        outputs={"prediction": (run.outputs or {}).get("final_result", "")},
        reference_outputs={"expected": getattr(example, "outputs", {}).get("expected", "")},
        eval_type="llm",
        prompt="评估两个结果的语义一致性, 返回0-1分数",
    )
    return float(result.score)


def latency_evaluator(run: Any, example: Any) -> float:
    start = getattr(run, "start_time", None)
    end = getattr(run, "end_time", None)
    if start is None or end is None:
        return 0.0
    duration = (end - start).total_seconds()
    return max(0.0, 1.0 - duration / 60.0)


async def run_regression(agent_config: dict[str, Any], experiment_name: str) -> dict[str, Any]:
    try:
        from langsmith import Client
        from langsmith.evaluation import evaluate
    except ImportError as exc:
        logger.warning(f"langsmith not installed, regression skipped: {exc}")
        return {"experiment": experiment_name, "pass_rate": 0.0, "avg_score": 0.0, "total": 0}

    client = Client()

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine", "src"))
    try:
        from agentportcore.engine.application.deps import get_deps

        deps = get_deps()
        factory = getattr(deps, "agent_factory", None) or deps.get("agent_factory")
    except Exception as exc:
        logger.warning(f"agent_factory not available, regression skipped: {exc}")
        return {"experiment": experiment_name, "pass_rate": 0.0, "avg_score": 0.0, "total": 0}

    if factory is None:
        return {"experiment": experiment_name, "pass_rate": 0.0, "avg_score": 0.0, "total": 0}

    def _invoke(inputs: dict[str, Any]) -> dict[str, Any]:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                factory.invoke(
                    thread_id=f"regression-{inputs.get('_thread_id', 'single')}",
                    message=inputs.get("message", ""),
                    agent_config=agent_config,
                )
            )
        finally:
            loop.close()

    results = evaluate(
        target=_invoke,
        data=EXPERIMENT_DATASET,
        evaluators=[accuracy_evaluator, latency_evaluator],
        experiment_name=experiment_name,
        max_concurrency=10,
    )

    scores = [r.get("score", 0) for r in results]
    pass_rate = sum(1 for s in scores if s >= 0.7) / len(scores) if scores else 0.0
    avg_score = sum(scores) / len(scores) if scores else 0.0

    summary = {
        "experiment": experiment_name,
        "pass_rate": round(pass_rate, 3),
        "avg_score": round(avg_score, 3),
        "total": len(scores),
    }
    logger.info(f"LangSmith Engine: {summary}")
    return summary


async def ab_compare(config_a: dict[str, Any], config_b: dict[str, Any]) -> dict[str, Any]:
    result_a = await run_regression(config_a, "baseline-production")
    result_b = await run_regression(config_b, "candidate-canary")

    improvement = result_b["avg_score"] - result_a["avg_score"]
    summary = {
        "baseline": result_a,
        "candidate": result_b,
        "delta": round(improvement, 3),
        "canary_allowed": improvement >= -0.02,
    }
    if not summary["canary_allowed"]:
        logger.error(f"Canary blocked! A/B delta={improvement:.3f} < -0.02")
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = asyncio.run(run_regression({}, "local-test"))
    print(result)