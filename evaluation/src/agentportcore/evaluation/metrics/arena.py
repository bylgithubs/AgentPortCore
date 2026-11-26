"""DeepEval Arena A/B 对比封装。

- ``build_arena_*``：把官方 ``ArenaGEval`` / ``ArenaTestCase`` / ``Contestant``
  的构造接线集中在这里（惰性导入 deepeval），供 L3 回归守门脚本调用；实际 LLM
  裁决由官方 metric 完成，不在此处实现判定逻辑。
- ``compare_versions``：当 ``ArenaGEval``（需在线 LLM）不可用时的回退方案
  ——对两版本预计算出的维度归一化分做轻量并排对比，仅输出人工参考结论，
  不替代官方 LLM 裁决（对齐实施方案「风险与待验证项」回退约定）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentportcore.evaluation.dimensions import EVAL_DIMENSION_BY_SLUG


@dataclass
class ArenaComparison:
    baseline_version: str
    candidate_version: str
    per_dimension: dict[str, dict[str, float | str]] = field(default_factory=dict)
    baseline_weighted: float = 0.0
    candidate_weighted: float = 0.0
    winner: str = "tie"
    regressed_dimensions: list[str] = field(default_factory=list)
    regressions_only: bool = True  # 离线对比仅作参考


def build_contestant(name: str, llm_test_case: Any, hyperparameters: dict[str, Any] | None = None):
    from deepeval.test_case.arena_test_case import Contestant

    return Contestant(name=name, test_case=llm_test_case, hyperparameters=hyperparameters or {})


def build_arena_test_case(contestants: list[Any]):
    from deepeval.test_case import ArenaTestCase

    return ArenaTestCase(contestants=contestants)


def build_arena_geval(name: str, criteria: str, model: str | None = None):
    from deepeval.metrics import ArenaGEval

    return ArenaGEval(name=name, criteria=criteria, model=model)


def compare_versions(
    baseline_version: str,
    candidate_version: str,
    baseline_scores: dict[str, float],
    candidate_scores: dict[str, float],
) -> ArenaComparison:
    """离线双版本并排对比（回退方案）。

    输入两版本在各维度上的归一化分（0-1），按 DIMENSION_REGISTRY 权重聚合，
    逐维度判定胜负并列出候选版本相对基线退化（candidate < baseline）的维度。
    """
    dims = set(baseline_scores) | set(candidate_scores)
    per_dimension: dict[str, dict[str, float | str]] = {}
    regressed: list[str] = []
    b_total = 0.0
    c_total = 0.0
    weight_sum = 0.0
    for slug in sorted(dims):
        b = float(baseline_scores.get(slug, 0.0))
        c = float(candidate_scores.get(slug, 0.0))
        if b > c:
            verdict = "baseline"
        elif c > b:
            verdict = "candidate"
        else:
            verdict = "tie"
        per_dimension[slug] = {"baseline": b, "candidate": c, "delta": round(c - b, 6), "winner": verdict}
        if c < b:
            regressed.append(slug)
        weight = EVAL_DIMENSION_BY_SLUG[slug].weight if slug in EVAL_DIMENSION_BY_SLUG else 0.0
        b_total += b * weight
        c_total += c * weight
        weight_sum += weight
    b_w = round(b_total / weight_sum, 6) if weight_sum else 0.0
    c_w = round(c_total / weight_sum, 6) if weight_sum else 0.0
    if c_w > b_w:
        winner = "candidate"
    elif b_w > c_w:
        winner = "baseline"
    else:
        winner = "tie"
    return ArenaComparison(
        baseline_version=baseline_version,
        candidate_version=candidate_version,
        per_dimension=per_dimension,
        baseline_weighted=b_w,
        candidate_weighted=c_w,
        winner=winner,
        regressed_dimensions=regressed,
    )


__all__ = [
    "ArenaComparison",
    "build_arena_geval",
    "build_arena_test_case",
    "build_contestant",
    "compare_versions",
]