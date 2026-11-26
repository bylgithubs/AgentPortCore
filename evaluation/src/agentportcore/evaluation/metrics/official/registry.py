"""维度 → scorer 构建器的注册表（Langfuse 主平台）。

将 14 维映射到各自的 scorer：
- ``langfuse_judge``：LLM-as-a-Judge（task/tool/instruction/dynamic_replan/
  orchestration/memory/safety/rag_quality），通过 Langfuse 实验平台运行，
  本地离线模式由 ``scorers.llm_judge`` 提供同口径兜底
- ``adapter``：官方框架薄适配（opa-py-wasm / SLO / 时延 / token / trace 完备性），
  消费 SUT 侧原始结果归一化

原 DeepEval / Ragas 执行绑定层已删除（见 ``scorers/`` 新实现），此处不再保留
旧 builder，避免新旧两套并存。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentportcore.evaluation.metrics.adapters.base import (
    BaseResultMetric,
    LatencyAdapter,
    PolicyViolationAdapter,
    SLOAdapter,
    TokenCostAdapter,
    TraceCompletenessAdapter,
)
from agentportcore.evaluation.scorers import LLM_JUDGE_DIMENSIONS
from agentportcore.evaluation.scorers.base import ScorerSpec
from agentportcore.evaluation.scorers.llm_judge import build_llm_judge_scorer

LANGFUSE_JUDGE_DIMENSIONS: tuple[str, ...] = LLM_JUDGE_DIMENSIONS

JUDGE_SCORER_BUILDERS: dict[str, Callable[[], ScorerSpec]] = {
    slug: (lambda s=slug: build_llm_judge_scorer(s)) for slug in LANGFUSE_JUDGE_DIMENSIONS
}

ADAPTER_BUILDERS: dict[str, type[BaseResultMetric]] = {
    "tenant_isolation": PolicyViolationAdapter,
    "access_control": PolicyViolationAdapter,
    "auditability": TraceCompletenessAdapter,
    "reliability": SLOAdapter,
    "latency": LatencyAdapter,
    "token_cost": TokenCostAdapter,
}


def metric_kind(slug: str) -> str:
    if slug in JUDGE_SCORER_BUILDERS:
        return "langfuse_judge"
    if slug in ADAPTER_BUILDERS:
        return "adapter"
    return "unknown"


def build_judge_scorer(slug: str) -> ScorerSpec:
    builder = JUDGE_SCORER_BUILDERS.get(slug)
    if builder is None:
        raise KeyError(f"no judge scorer builder for dimension: {slug!r}")
    return builder()


def build_adapter(slug: str) -> BaseResultMetric:
    cls = ADAPTER_BUILDERS.get(slug)
    if cls is None:
        raise KeyError(f"no adapter builder for dimension: {slug!r}")
    return cls(slug=slug)


__all__ = [
    "ADAPTER_BUILDERS",
    "JUDGE_SCORER_BUILDERS",
    "LANGFUSE_JUDGE_DIMENSIONS",
    "build_adapter",
    "build_judge_scorer",
    "metric_kind",
]