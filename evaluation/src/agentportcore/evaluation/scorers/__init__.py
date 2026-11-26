"""Langfuse scorer 注册中心。

汇总所有维度的 scorer（LLM-judge / adapter / 自研确定性），提供统一调度：
``run_scorers(output, expected, context, dimensions) -> dict[slug, float]``。
可直接作为 Langfuse ``run_experiment`` 的 evaluators，也可在离线模式本地调用。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .adapter_scorers import all_adapter_scorers
from .base import ScorerSpec
from .dag_scorer import DAG_SCORER
from .llm_judge import LLM_JUDGE_DIMENSIONS, all_llm_judge_scorers


def build_scorer_registry() -> dict[str, ScorerSpec]:
    """构建 slug → ScorerSpec 全量注册表（惰性，每次调用重建以拾取配置变更）。"""
    registry: dict[str, ScorerSpec] = {}
    registry.update(all_llm_judge_scorers())
    registry.update(all_adapter_scorers())
    registry["dag_structure"] = DAG_SCORER
    return registry


def get_scorer(slug: str) -> ScorerSpec | None:
    return build_scorer_registry().get(slug)


def run_scorers(
    output: Any,
    expected: Any = None,
    context: Mapping[str, Any] | None = None,
    dimensions: Iterable[str] | None = None,
) -> dict[str, float]:
    """对单条样本运行指定维度的 scorer，返回 {slug: score}（SKIPPED 维度不出现）。"""
    registry = build_scorer_registry()
    targets = list(dimensions) if dimensions is not None else list(registry)
    scores: dict[str, float] = {}
    for slug in targets:
        spec = registry.get(slug)
        if spec is None:
            continue
        value = spec.fn(output, expected, context)
        if value is not None:
            scores[slug] = value
    return scores


__all__ = [
    "DAG_SCORER",
    "LLM_JUDGE_DIMENSIONS",
    "ScorerSpec",
    "build_scorer_registry",
    "get_scorer",
    "run_scorers",
]