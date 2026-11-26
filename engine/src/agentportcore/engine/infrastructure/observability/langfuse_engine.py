"""Langfuse 实验 / 自动回归 / A/B 对比引擎（替换原 LangSmith Engine 回归闭环）。

每次发布前自动跑 baseline 任务，通过率 < threshold 自动阻断；
A/B 对比：新旧 Agent 配置并行跑相同 baseline，candidate 不劣于 baseline 才能灰度。

设计：
  * target_fn 由调用方注入（接受 inputs dict，返回 dict），不硬编码编排入口，
    兼容 LangGraph Server / swarm_v20 / 自研 orchestrator。
  * 底层复用 ``agentportcore.evaluation`` 的 Langfuse 客户端与 scorer 注册表，
    评测维度与离线评测共享同一套口径，避免双轨。
  * 未配置 Langfuse（缺公钥/私钥或鉴权失败）时，所有方法 best-effort 降级返回
    零分摘要，绝不抛错阻断主流程。
"""

from __future__ import annotations

import inspect
import logging
from typing import Any, Awaitable, Callable

from agentportcore.evaluation import langfuse_client
from agentportcore.evaluation.scorers import run_scorers

logger = logging.getLogger(__name__)

EXPERIMENT_DATASET = "agentportcore-baseline-v1"
DEFAULT_PASS_THRESHOLD = 0.7
DEFAULT_LATENCY_WEIGHT = 60.0

TargetFn = Callable[[dict[str, Any]], Any] | Callable[[dict[str, Any]], Awaitable[Any]]


def _item_inputs(item: Any) -> dict[str, Any]:
    """把 Langfuse 数据集条目适配为 target_fn 期望的 inputs dict。"""
    inp = langfuse_client._item_field(item, "input")  # noqa: SLF001 - 同体系复用
    if isinstance(inp, dict):
        return dict(inp)
    return {"input": inp, "message": inp}


def _output_text(output: Any) -> str:
    if isinstance(output, dict):
        return str(output.get("final_result") or output.get("output") or output)
    return str(output or "")


def _make_task(target_fn: TargetFn) -> Callable[..., Any]:
    """构造 Langfuse task：``task(*, item, **kwargs)``，兼容 sync/async target_fn。"""
    name = getattr(target_fn, "__name__", "target")
    if inspect.iscoroutinefunction(target_fn):
        async def task(*, item: Any, **_kwargs: Any) -> Any:  # noqa: ANN001
            return await target_fn(_item_inputs(item))  # type: ignore[misc]
    else:
        def task(*, item: Any, **_kwargs: Any) -> Any:  # noqa: ANN001
            return target_fn(_item_inputs(item))  # type: ignore[misc]
    task.__name__ = name  # type: ignore[attr-defined]
    return task


# ── Langfuse evaluators（签名：(*, input, output, expected_output=None, **kwargs)）──


def accuracy_evaluator(
    *, input: Any = None, output: Any = None, expected_output: Any = None, **_kwargs: Any
) -> float | None:
    """语义准确度：复用评测内核的 task_completion 维度（LLM-judge，未启用时 SKIPPED）。"""
    text = _output_text(output)
    scores = run_scorers(text, expected_output, {"input": input}, dimensions=["task_completion"])
    v = scores.get("task_completion")
    return float(v) if v is not None else None


def latency_evaluator(
    *, input: Any = None, output: Any = None, expected_output: Any = None, **_kwargs: Any
) -> float | None:
    """延迟分（越快分越高，默认 60s 归一化）。无延迟数据时 SKIPPED。"""
    duration: float | None = None
    if isinstance(output, dict):
        raw = output.get("latency_seconds")
        if raw is not None:
            try:
                duration = float(raw)
            except (TypeError, ValueError):
                duration = None
    if duration is None:
        return None
    return max(0.0, 1.0 - duration / DEFAULT_LATENCY_WEIGHT)


_DEFAULT_EVALUATORS: list[Callable[..., Any]] = [accuracy_evaluator, latency_evaluator]


def _aggregate(result: Any, pass_threshold: float) -> dict[str, Any]:
    item_scores: list[float] = []
    for ir in getattr(result, "item_results", []) or []:
        vals = [
            float(e.value)
            for e in getattr(ir, "evaluations", []) or []
            if isinstance(getattr(e, "value", None), (int, float))
        ]
        item_scores.append(sum(vals) / len(vals) if vals else 0.0)
    total = len(item_scores)
    pass_count = sum(1 for s in item_scores if s >= pass_threshold)
    pass_rate = pass_count / total if total else 0.0
    avg_score = sum(item_scores) / total if total else 0.0
    return {
        "pass_rate": round(pass_rate, 3),
        "avg_score": round(avg_score, 3),
        "total": total,
        "pass_count": pass_count,
        "pass_threshold": pass_threshold,
    }


async def run_regression(
    target_fn: TargetFn,
    experiment_name: str,
    *,
    dataset_name: str = EXPERIMENT_DATASET,
    evaluators: list[Callable[..., Any]] | None = None,
    max_concurrency: int = 10,
    pass_threshold: float = DEFAULT_PASS_THRESHOLD,
) -> dict[str, Any]:
    """运行一次 Langfuse 自动回归实验，返回通过率/均分摘要。"""
    evals = evaluators if evaluators is not None else _DEFAULT_EVALUATORS
    result = langfuse_client.run_experiment(
        experiment_name,
        dataset_name=dataset_name,
        task=_make_task(target_fn),
        evaluators=evals,
        max_concurrency=max_concurrency,
        metadata={"kind": "regression"},
    )
    if result is None:
        logger.warning("[LangfuseEngine] run_experiment skipped (langfuse not configured or failed)")
        return {
            "experiment": experiment_name,
            "dataset": dataset_name,
            "pass_rate": 0.0,
            "avg_score": 0.0,
            "total": 0,
            "blocked": True,
            "pass_threshold": pass_threshold,
            "error": "langfuse not configured or run_experiment failed",
        }

    agg = _aggregate(result, pass_threshold)
    summary = {
        "experiment": experiment_name,
        "dataset": dataset_name,
        "pass_rate": agg["pass_rate"],
        "avg_score": agg["avg_score"],
        "total": agg["total"],
        "pass_count": agg["pass_count"],
        "blocked": agg["pass_rate"] < pass_threshold,
        "pass_threshold": pass_threshold,
        "experiment_url": getattr(result, "experiment_url", None),
    }
    if summary["blocked"]:
        logger.error(
            f"[LangfuseEngine] REGRESSION BLOCKED! pass_rate={agg['pass_rate']:.3f} < {pass_threshold}"
        )
    else:
        logger.info(f"[LangfuseEngine] {summary}")
    return summary


async def ab_compare(
    target_a: TargetFn,
    target_b: TargetFn,
    *,
    dataset_name: str = EXPERIMENT_DATASET,
    evaluators: list[Callable[..., Any]] | None = None,
    max_concurrency: int = 10,
    canary_delta_tolerance: float = -0.02,
) -> dict[str, Any]:
    """A/B 对比：baseline(A) vs candidate(B)，B 不劣于 A 超过 tolerance 才允许灰度。"""
    result_a = await run_regression(
        target_a, "baseline-production",
        dataset_name=dataset_name, evaluators=evaluators, max_concurrency=max_concurrency,
    )
    result_b = await run_regression(
        target_b, "candidate-canary",
        dataset_name=dataset_name, evaluators=evaluators, max_concurrency=max_concurrency,
    )

    improvement = result_b["avg_score"] - result_a["avg_score"]
    pass_rate_delta = result_b["pass_rate"] - result_a["pass_rate"]
    summary = {
        "baseline": result_a,
        "candidate": result_b,
        "delta_avg_score": round(improvement, 3),
        "delta_pass_rate": round(pass_rate_delta, 3),
        "canary_allowed": improvement >= canary_delta_tolerance and pass_rate_delta >= -0.05,
        "tolerance_avg": canary_delta_tolerance,
        "tolerance_pass_rate": -0.05,
    }
    if not summary["canary_allowed"]:
        logger.error(
            f"[LangfuseEngine] Canary BLOCKED! delta_avg={improvement:+.3f}, "
            f"delta_pass={pass_rate_delta:+.3f}"
        )
    else:
        logger.info(f"[LangfuseEngine] Canary ALLOWED: {summary}")
    return summary


def ensure_dataset(
    dataset_name: str,
    examples: list[dict[str, Any]],
    *,
    description: str = "AgentPortCore baseline regression dataset",
) -> Any | None:
    """确保 Langfuse 数据集存在，不存在则创建并写入样例（兼容 legacy inputs/outputs 形态）。"""
    items: list[dict[str, Any]] = []
    for ex in examples:
        inp = ex.get("inputs") if "inputs" in ex else ex.get("input")
        out = ex.get("outputs") if "outputs" in ex else ex.get("expected_output")
        items.append(
            {
                "input": inp,
                "expected_output": out,
                "metadata": ex.get("metadata"),
                "id": ex.get("id"),
            }
        )
    return langfuse_client.ensure_dataset(dataset_name, items, description=description)


__all__ = [
    "EXPERIMENT_DATASET",
    "DEFAULT_PASS_THRESHOLD",
    "ab_compare",
    "accuracy_evaluator",
    "ensure_dataset",
    "latency_evaluator",
    "run_regression",
]