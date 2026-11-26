"""Langfuse scorer 公共协议与辅助。

一个 scorer 是形如 ``(output, expected, context) -> float | None`` 的纯函数：
返回 ``[0, 1]`` 归一化分值；无法评分（缺数据 / 无 LLM / 不适用）返回 ``None``，
由调用方按 SKIPPED 处理。所有 scorer 均为框架无关，可直接作为 Langfuse
``run_experiment`` / ``run_batched_evaluation`` 的 evaluator 入参，也可在
离线模式下本地调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

ScoreContext = Mapping[str, Any]


@runtime_checkable
class ScorerFn(Protocol):
    def __call__(self, output: Any, expected: Any = None, context: ScoreContext | None = None) -> float | None: ...


@dataclass(frozen=True)
class ScorerSpec:
    slug: str
    fn: ScorerFn
    source: str = ""
    description: str = ""
    data_type: str = "NUMERIC"


def clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def make_numeric_scorer(
    slug: str,
    fn: Callable[[Any, Any, ScoreContext | None], float | None],
    *,
    source: str = "",
    description: str = "",
) -> ScorerSpec:
    def _wrapped(output: Any, expected: Any = None, context: ScoreContext | None = None) -> float | None:
        try:
            raw = fn(output, expected, context)
        except Exception:  # noqa: BLE001 - scorer 绝不抛错阻断主流程
            return None
        if raw is None:
            return None
        try:
            return clamp(raw)
        except (TypeError, ValueError):
            return None

    _wrapped.__name__ = f"scorer_{slug}"  # type: ignore[attr-defined]
    return ScorerSpec(slug=slug, fn=_wrapped, source=source, description=description)