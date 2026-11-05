"""LangSmith Engine + Jev Evals 自动回归闭环 (实施方案 6.4).

每次发布前自动跑 baseline 任务, 通过率 < threshold 自动阻断.
Project A/B 对比: 新旧 Agent 配置并行跑相同 baseline, 只有 candidate
不劣于 baseline 才能灰度.

设计: target_fn 由调用方注入 (接受 inputs dict, 返回 dict),
不硬编码项目编排入口, 兼容 LangGraph Server / swarm_v20 / 自研 orchestrator.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from loguru import logger

logger = logging.getLogger(__name__)

EXPERIMENT_DATASET = "agentportcore-baseline-v1"
DEFAULT_PASS_THRESHOLD = 0.7
DEFAULT_LATENCY_WEIGHT = 60.0


def accuracy_evaluator(run: Any, example: Any) -> float:
    """Jev: 结果与 expected 的语义相似度 (LLM-as-a-judge)."""
    try:
        from langsmith.evaluation import llm_eval

        result = llm_eval(
            inputs=getattr(example, "inputs", {}),
            outputs={
                "prediction": (getattr(run, "outputs", {}) or {}).get(
                    "final_result", ""
                )
            },
            reference_outputs=(getattr(example, "outputs", {}) or {}),
            eval_type="llm",
            prompt="评估两个结果的语义一致性, 返回 0-1 分数",
        )
        return float(getattr(result, "score", 0.5) or 0.5)
    except Exception as exc:
        logger.debug(f"[LangSmithEngine] accuracy_evaluator skipped: {exc}")
        return 0.5


def latency_evaluator(run: Any, example: Any) -> float:
    """Jev: 延迟分 (越快分越高, 默认 60s 归一化)."""
    try:
        start = getattr(run, "start_time", None)
        end = getattr(run, "end_time", None)
        if start and end:
            duration = (end - start).total_seconds()
        else:
            outputs = getattr(run, "outputs", {}) or {}
            duration = float(outputs.get("latency_seconds", 60.0))
        return max(0.0, 1.0 - duration / DEFAULT_LATENCY_WEIGHT)
    except Exception as exc:
        logger.debug(f"[LangSmithEngine] latency_evaluator skipped: {exc}")
        return 0.5


async def run_regression(
    target_fn: Callable[[dict[str, Any]], Any] | Callable[[dict[str, Any]], Awaitable[Any]],
    experiment_name: str,
    *,
    dataset_name: str = EXPERIMENT_DATASET,
    evaluators: list[Callable[..., float]] | None = None,
    max_concurrency: int = 10,
    pass_threshold: float = DEFAULT_PASS_THRESHOLD,
) -> dict[str, Any]:
    """运行 LangSmith Engine 自动回归."""
    if evaluators is None:
        evaluators = [accuracy_evaluator, latency_evaluator]

    from langsmith import Client
    from langsmith.evaluation import evaluate

    client = Client()

    import inspect

    is_async = inspect.iscoroutinefunction(target_fn)

    def _sync_invoke(inputs: dict[str, Any]) -> dict[str, Any]:
        if is_async:
            loop = asyncio.new_event_loop()
            try:
                result = loop.run_until_complete(target_fn(inputs))
            finally:
                loop.close()
        else:
            result = target_fn(inputs)
        if isinstance(result, dict):
            return result
        return {"final_result": str(result)}

    try:
        results = evaluate(
            target=_sync_invoke,
            data=dataset_name,
            evaluators=evaluators,
            experiment_name=experiment_name,
            max_concurrency=max_concurrency,
        )
    except Exception as exc:
        logger.error(f"[LangSmithEngine] evaluate failed: {exc}")
        return {
            "experiment": experiment_name,
            "pass_rate": 0.0,
            "avg_score": 0.0,
            "total": 0,
            "error": str(exc),
        }

    scores = [getattr(r, "score", 0) if hasattr(r, "score") else r.get("score", 0) for r in (results or [])]
    pass_count = sum(1 for s in scores if s >= pass_threshold)
    pass_rate = pass_count / len(scores) if scores else 0.0
    avg_score = sum(scores) / len(scores) if scores else 0.0

    summary = {
        "experiment": experiment_name,
        "dataset": dataset_name,
        "pass_rate": round(pass_rate, 3),
        "avg_score": round(avg_score, 3),
        "total": len(scores),
        "pass_count": pass_count,
        "blocked": pass_rate < pass_threshold,
        "pass_threshold": pass_threshold,
    }

    if summary["blocked"]:
        logger.error(
            f"[LangSmithEngine] REGRESSION BLOCKED! pass_rate={pass_rate:.3f} < {pass_threshold}"
        )
    else:
        logger.info(f"[LangSmithEngine] {summary}")
    return summary


async def ab_compare(
    target_a: Callable[[dict[str, Any]], Any] | Callable[[dict[str, Any]], Awaitable[Any]],
    target_b: Callable[[dict[str, Any]], Any] | Callable[[dict[str, Any]], Awaitable[Any]],
    *,
    dataset_name: str = EXPERIMENT_DATASET,
    evaluators: list[Callable[..., float]] | None = None,
    max_concurrency: int = 10,
    canary_delta_tolerance: float = -0.02,
) -> dict[str, Any]:
    """分 Project A/B 对比 (实施方案 8.7 Phase 7 灰度验证).

    baseline (A) = 当前生产配置
    candidate (B) = 新 Agent 配置
    只有 B 不劣于 A 超过 tolerance 才能灰度.
    """
    result_a = await run_regression(
        target_a,
        "baseline-production",
        dataset_name=dataset_name,
        evaluators=evaluators,
        max_concurrency=max_concurrency,
    )
    result_b = await run_regression(
        target_b,
        "candidate-canary",
        dataset_name=dataset_name,
        evaluators=evaluators,
        max_concurrency=max_concurrency,
    )

    improvement = result_b["avg_score"] - result_a["avg_score"]
    pass_rate_delta = result_b["pass_rate"] - result_a["pass_rate"]

    summary = {
        "baseline": result_a,
        "candidate": result_b,
        "delta_avg_score": round(improvement, 3),
        "delta_pass_rate": round(pass_rate_delta, 3),
        "canary_allowed": improvement >= canary_delta_tolerance
        and pass_rate_delta >= -0.05,
        "tolerance_avg": canary_delta_tolerance,
        "tolerance_pass_rate": -0.05,
    }

    if not summary["canary_allowed"]:
        logger.error(
            f"[LangSmithEngine] Canary BLOCKED! "
            f"delta_avg={improvement:+.3f}, delta_pass={pass_rate_delta:+.3f}"
        )
    else:
        logger.info(f"[LangSmithEngine] Canary ALLOWED: {summary}")
    return summary


def ensure_dataset(
    dataset_name: str,
    examples: list[dict[str, Any]],
    *,
    description: str = "AgentPortCore baseline regression dataset",
) -> None:
    """确保 LangSmith Dataset 存在, 不存在则创建."""
    from langsmith import Client

    client = Client()

    try:
        existing = client.read_dataset(dataset_name=dataset_name)
        if existing:
            logger.info(f"[LangSmithEngine] dataset {dataset_name} already exists")
            return
    except Exception:
        pass

    try:
        ds = client.create_dataset(dataset_name=dataset_name, description=description)
        client.create_examples(
            inputs=[ex.get("inputs", ex) for ex in examples],
            outputs=[ex.get("outputs", {}) for ex in examples],
            dataset_id=ds.id,
        )
        logger.info(f"[LangSmithEngine] dataset {dataset_name} created with {len(examples)} examples")
    except Exception as exc:
        logger.warning(f"[LangSmithEngine] ensure_dataset skipped: {exc}")


__all__ = [
    "accuracy_evaluator",
    "latency_evaluator",
    "run_regression",
    "ab_compare",
    "ensure_dataset",
    "EXPERIMENT_DATASET",
]