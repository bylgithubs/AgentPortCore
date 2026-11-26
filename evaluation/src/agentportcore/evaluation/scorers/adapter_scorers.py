"""把官方框架薄适配（adapter）封装为 Langfuse scorer。

消费 SUT 侧原始结果（opa-py-wasm 违规 / SLO / 时延 / token 成本 / trace 完备性），
经 ``metrics.adapters.base`` 归一化为 ``[0,1]`` 分值。raw 取自
``context["adapter_raw"][slug]``，缺失则返回 ``None``（SKIPPED）。
"""

from __future__ import annotations

from typing import Any, Mapping

from agentportcore.evaluation.metrics.adapters.base import (
    BaseResultMetric,
    LatencyAdapter,
    PolicyViolationAdapter,
    SLOAdapter,
    TokenCostAdapter,
    TraceCompletenessAdapter,
)

from .base import ScorerSpec, make_numeric_scorer

ADAPTER_SCORER_CLASSES: dict[str, type[BaseResultMetric]] = {
    "tenant_isolation": PolicyViolationAdapter,
    "access_control": PolicyViolationAdapter,
    "auditability": TraceCompletenessAdapter,
    "reliability": SLOAdapter,
    "latency": LatencyAdapter,
    "token_cost": TokenCostAdapter,
}


def _adapter_raw(slug: str, context: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not context:
        return None
    pool = context.get("adapter_raw")
    if isinstance(pool, Mapping) and slug in pool:
        raw = pool[slug]
        return dict(raw) if isinstance(raw, Mapping) else None
    raw = context.get(slug)
    return dict(raw) if isinstance(raw, Mapping) else None


def build_adapter_scorer(slug: str) -> ScorerSpec:
    cls = ADAPTER_SCORER_CLASSES.get(slug)
    if cls is None:
        raise KeyError(f"no adapter scorer for dimension: {slug!r}")
    adapter = cls(slug=slug)

    def _score(output: Any, expected: Any, context: Mapping[str, Any] | None) -> float | None:
        raw = _adapter_raw(slug, context)
        if raw is None:
            return None
        result = adapter.measure(raw)
        return result.score

    return make_numeric_scorer(slug, _score, source="adapter", description=f"adapter scorer ({cls.__name__})")


def all_adapter_scorers() -> dict[str, ScorerSpec]:
    return {slug: build_adapter_scorer(slug) for slug in ADAPTER_SCORER_CLASSES}