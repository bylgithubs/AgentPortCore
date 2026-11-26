"""维度 → metric 构建器的注册表。

将 14 维映射到各自的官方 metric / 薄适配 metric 构建器：
- DeepEval 原生 metric（task/tool/instruction/dynamic_replan/orchestration/memory/safety）
- Ragas 官方指标（rag_quality）
- 官方框架薄适配（tenant_isolation / access_control / auditability / reliability / latency）
- token_cost 由 OTel metrics + prometheus 消费，留由 online/性能层填充
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentportcore.evaluation.metrics.adapters.base import (
    BaseResultMetric,
    LatencyAdapter,
    PolicyViolationAdapter,
    SLOAdapter,
    TraceCompletenessAdapter,
)
from agentportcore.evaluation.metrics.official.deepeval_metrics import (
    make_dynamic_replan,
    make_instruction_following,
    make_memory,
    make_orchestration,
    make_safety,
    make_task_completion,
    make_tool_calling,
)
from agentportcore.evaluation.metrics.official.ragas_metrics import make_ragas

DEEPEVAL_METRIC_BUILDERS: dict[str, Callable[..., Any]] = {
    "task_completion": make_task_completion,
    "tool_calling": make_tool_calling,
    "instruction_following": make_instruction_following,
    "dynamic_replan": make_dynamic_replan,
    "orchestration_correctness": make_orchestration,
    "memory_consistency": make_memory,
    "safety": make_safety,
}

RAGAS_METRIC_BUILDERS: dict[str, Callable[..., Any]] = {
    "rag_quality": make_ragas,
}

ADAPTER_BUILDERS: dict[str, type[BaseResultMetric]] = {
    "tenant_isolation": PolicyViolationAdapter,
    "access_control": PolicyViolationAdapter,
    "auditability": TraceCompletenessAdapter,
    "reliability": SLOAdapter,
    "latency": LatencyAdapter,
}


def metric_kind(slug: str) -> str:
    if slug in DEEPEVAL_METRIC_BUILDERS:
        return "deepeval"
    if slug in RAGAS_METRIC_BUILDERS:
        return "ragas"
    if slug in ADAPTER_BUILDERS:
        return "adapter"
    if slug == "token_cost":
        return "otel_metric"
    return "unknown"


def build_deepeval_metrics(slug: str, **kwargs: Any) -> Any:
    builder = DEEPEVAL_METRIC_BUILDERS.get(slug)
    if builder is None:
        raise KeyError(f"no DeepEval metric builder for dimension: {slug!r}")
    return builder(**kwargs)


def build_adapter(slug: str) -> BaseResultMetric:
    cls = ADAPTER_BUILDERS.get(slug)
    if cls is None:
        raise KeyError(f"no adapter builder for dimension: {slug!r}")
    return cls(slug=slug)


__all__ = [
    "ADAPTER_BUILDERS",
    "DEEPEVAL_METRIC_BUILDERS",
    "RAGAS_METRIC_BUILDERS",
    "build_adapter",
    "build_deepeval_metrics",
    "metric_kind",
]