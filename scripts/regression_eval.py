"""Langfuse Engine 自动回归闭环 — 替换原 LangSmith 回归。

每次发布前自动跑 baseline 任务, 通过率 < 阈值 自动阻断发布.
打分维度复用评测内核 scorer 注册表: task_completion (LLM-Judge) / latency.

CI 用法:
    uv run python scripts/regression_eval.py --threshold 0.95 --format pass_rate
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from typing import Any

logger = logging.getLogger(__name__)

EXPERIMENT_DATASET = "agentportcore-baseline-v1"


def _build_target_fn(agent_config: dict[str, Any]):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine", "src"))
    try:
        from agentportcore.engine.application.deps import get_deps

        deps = get_deps()
        factory = getattr(deps, "agent_factory", None) or deps.get("agent_factory")
    except Exception as exc:
        logger.warning(f"agent_factory not available, regression skipped: {exc}")
        return None

    if factory is None:
        return None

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

    return _invoke


async def run_regression(
    agent_config: dict[str, Any],
    experiment_name: str,
    *,
    dataset_name: str = EXPERIMENT_DATASET,
    pass_threshold: float = 0.7,
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.observability.langfuse_engine import run_regression as engine_run

    target = _build_target_fn(agent_config)
    if target is None:
        return {"experiment": experiment_name, "pass_rate": 0.0, "avg_score": 0.0, "total": 0, "blocked": True}

    return await engine_run(
        target,
        experiment_name,
        dataset_name=dataset_name,
        pass_threshold=pass_threshold,
    )


async def ab_compare(config_a: dict[str, Any], config_b: dict[str, Any]) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.observability.langfuse_engine import ab_compare as engine_ab

    target_a = _build_target_fn(config_a)
    target_b = _build_target_fn(config_b)
    if target_a is None or target_b is None:
        return {
            "baseline": {}, "candidate": {},
            "canary_allowed": False,
            "error": "agent_factory unavailable",
        }
    return await engine_ab(target_a, target_b)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Langfuse Engine regression gate")
    parser.add_argument("--threshold", type=float, default=0.95,
                        help="aggregate pass_rate gate threshold (default 0.95)")
    parser.add_argument("--format", choices=["pass_rate", "json"], default="json",
                        help="output format: 'pass_rate' prints the bare float, 'json' prints the summary dict")
    parser.add_argument("--name", default="local-test", help="experiment name")
    parser.add_argument("--dataset", default=EXPERIMENT_DATASET, help="Langfuse dataset name")
    return parser.parse_args()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args()
    result = asyncio.run(run_regression({}, args.name, dataset_name=args.dataset))
    if args.format == "pass_rate":
        print(result.get("pass_rate", 0.0))
    else:
        print(result)