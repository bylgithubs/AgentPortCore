"""DAG 拓扑结构差分 scorer（自研、确定性、零 LLM）。

官方框架无对应能力，保留为 Langfuse 的 custom code scorer，覆盖编排拓扑层的
节点覆盖 / 波次 / 节点数一致性（对应 ``orchestration_correctness`` 的结构子面）。
"""

from __future__ import annotations

from typing import Any, Mapping

from agentportcore.evaluation.metrics.custom.dag_structure_diff import GoldenTrace, diff_traces

from .base import ScorerSpec, make_numeric_scorer


def _as_trace(value: Any) -> GoldenTrace | None:
    if value is None:
        return None
    if isinstance(value, GoldenTrace):
        return value
    if isinstance(value, Mapping):
        try:
            return GoldenTrace.from_dict(dict(value))
        except Exception:  # noqa: BLE001
            return None
    return None


def _score(output: Any, expected: Any, context: Mapping[str, Any] | None) -> float | None:
    ctx = context or {}
    golden = _as_trace(ctx.get("dag_golden") or expected)
    current = _as_trace(ctx.get("dag_current") or output)
    if golden is None or current is None:
        return None
    return diff_traces(golden, current).score


DAG_SCORER: ScorerSpec = make_numeric_scorer(
    "dag_structure",
    _score,
    source="dag_structure_diff",
    description="DAG topology structural diff (deterministic, zero-LLM)",
)


def dag_structure_scorer(output: Any, expected: Any = None, context: Mapping[str, Any] | None = None) -> float | None:
    return DAG_SCORER.fn(output, expected, context)