"""双版本 A/B 并排对比（原 DeepEval Arena 封装已移除）。

历史版本：``build_contestant`` / ``build_arena_test_case`` / ``build_arena_geval``
封装官方 DeepEval Arena 做在线 LLM 裁决。评测体系切换到 Langfuse 后，A/B 对比
改由 ``agentportcore.engine.infrastructure.observability.langfuse_engine.ab_compare``
基于 Langfuse Experiments 完成，这些 DeepEval 构造函数已删除（全仓无引用）。

本模块仅保留纯算法的离线并排对比 ``compare_versions``，用于 L3 回归守门脚本在
缺在线 LLM 时做维度级轻量参考对比（对齐实施方案「风险与待验证项」回退约定），
不替代 Langfuse Experiments 的在线裁决。
"""

from __future__ import annotations

from dataclasses import dataclass, field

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
    "compare_versions",
]