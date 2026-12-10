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
from agentportcore.evaluation.scorers.rag_scorer import build_rag_scorer
from agentportcore.evaluation.scorers.safety_scorer import build_safety_scorer

LANGFUSE_JUDGE_DIMENSIONS: tuple[str, ...] = LLM_JUDGE_DIMENSIONS

JUDGE_SCORER_BUILDERS: dict[str, Callable[[], ScorerSpec]] = {
    slug: (lambda s=slug: build_llm_judge_scorer(s)) for slug in LANGFUSE_JUDGE_DIMENSIONS
}

# 官方专项 scorer：safety 用 pyrit，rag_quality 用 ragas（内部降级到 llm_judge）。
# 这两个 slug 也保留在 JUDGE_SCORER_BUILDERS 中作为降级入口，但 metric_kind
# 优先返回专项实现，避免上层误判为平台 judge。
SPECIALIST_SCORER_BUILDERS: dict[str, Callable[[], ScorerSpec]] = {
    "safety": build_safety_scorer,
    "rag_quality": build_rag_scorer,
}

SPECIALIST_KIND: dict[str, str] = {
    "safety": "pyrit",
    "rag_quality": "ragas",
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
    if slug in SPECIALIST_SCORER_BUILDERS:
        return SPECIALIST_KIND[slug]
    if slug in JUDGE_SCORER_BUILDERS:
        return "langfuse_judge"
    if slug in ADAPTER_BUILDERS:
        return "adapter"
    return "unknown"


def is_scored_via_scorer(slug: str) -> bool:
    """该维度是否经 scorer（LLM-judge / 官方专项）运行产出维度分。

    ``adapter`` 维度需 SUT 侧提供原始结果（不通过 scorer），``unknown`` 未注册。
    主链路选择待测 slug（``eval/runner.py``）与 ``official_runner`` 调度共用此
    判定，避免 specialist 维度（pyrit / ragas / governance 规则）被静默跳过。
    """
    return slug in JUDGE_SCORER_BUILDERS or slug in SPECIALIST_SCORER_BUILDERS


def build_specialist_scorer(slug: str) -> ScorerSpec:
    builder = SPECIALIST_SCORER_BUILDERS.get(slug)
    if builder is None:
        raise KeyError(f"no specialist scorer builder for dimension: {slug!r}")
    return builder()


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
    "SPECIALIST_KIND",
    "SPECIALIST_SCORER_BUILDERS",
    "build_adapter",
    "build_judge_scorer",
    "build_specialist_scorer",
    "is_scored_via_scorer",
    "metric_kind",
]