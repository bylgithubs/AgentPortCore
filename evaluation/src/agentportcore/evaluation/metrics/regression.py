"""版本回归对比守门（报告级，离线可测）。

对齐实施方案 §5.3 / §6 Phase 3「版本回归对比（候选 vs baseline 裁决回退）」
与 §7 风险 #1 的回退约定：DeepEval ``ArenaGEval`` 真实 pairwise 需在线 LLM，
默认模式不可用时退化为本模块的轻量双版本报告并排对比——**仅作人工裁决参考**，
默认不阻塞门禁（显式 ``--block`` 或在线 pairwise 才阻塞），不替代官方裁决。

本模块纯函数消费两份 ``EvalReport.to_dict()`` 产物，不依赖 LLM 与外部服务，
可在 CI 离线运行。维度级退化判定复用 ``arena.compare_versions``。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from agentportcore.evaluation.metrics.arena import ArenaComparison, compare_versions


@dataclass
class RegressionResult:
    """两份报告的回归对比结论。"""

    baseline_label: str = "baseline"
    candidate_label: str = "candidate"
    baseline_total: float = 0.0
    candidate_total: float = 0.0
    total_delta: float = 0.0
    overall_pass_flip_to_fail: bool = False
    level_deltas: dict[str, float] = field(default_factory=dict)
    failed_count_deltas: dict[str, int] = field(default_factory=dict)
    dimension_comparison: ArenaComparison | None = None
    regressed_dimensions: list[str] = field(default_factory=list)
    blocking: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def has_regression(self) -> bool:
        return bool(self.reasons)

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline_label,
            "candidate": self.candidate_label,
            "baseline_total": self.baseline_total,
            "candidate_total": self.candidate_total,
            "total_delta": self.total_delta,
            "overall_pass_flip_to_fail": self.overall_pass_flip_to_fail,
            "level_deltas": self.level_deltas,
            "failed_count_deltas": self.failed_count_deltas,
            "regressed_dimensions": self.regressed_dimensions,
            "dimension_comparison": (
                self.dimension_comparison.__dict__ if self.dimension_comparison else None
            ),
            "blocking": self.blocking,
            "reasons": self.reasons,
        }


def _dim_scores(report: dict[str, Any]) -> dict[str, float]:
    """从报告 dict 提取 {slug: score}（仅归一化分，供 compare_versions 使用）。"""
    out: dict[str, float] = {}
    for d in report.get("dimensions") or []:
        slug = d.get("slug")
        score = d.get("score")
        if slug and score is not None:
            try:
                out[slug] = float(score)
            except (TypeError, ValueError):
                continue
    return out


def compare_reports(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    baseline_label: str = "baseline",
    candidate_label: str = "candidate",
    total_threshold: float = 0.0,
    dim_threshold: float = 0.0,
    block_on_regression: bool = False,
) -> RegressionResult:
    """对比两份评测报告，判定候选版本相对基线的退化。

    退化判定（任一命中即记入 ``reasons``）：
    - 总分退化：``candidate.total - baseline.total < -total_threshold``
    - pass 翻转：baseline ``overall_pass=True`` → candidate ``False``
    - 维度退化：任一一维度归一化分下降超过 ``dim_threshold``

    ``blocking`` 仅在 ``block_on_regression=True`` 且存在退化时为 True；
    默认 False，仅输出参考结论（对齐 §7 回退约定：不阻塞门禁）。
    """
    reasons: list[str] = []

    b_total = float(baseline.get("total_score", 0.0) or 0.0)
    c_total = float(candidate.get("total_score", 0.0) or 0.0)
    total_delta = round(c_total - b_total, 6)

    b_pass = bool(baseline.get("overall_pass", False))
    c_pass = bool(candidate.get("overall_pass", False))
    pass_flip = b_pass and not c_pass

    b_levels = baseline.get("level_scores") or {}
    c_levels = candidate.get("level_scores") or {}
    level_deltas = {
        lvl: round(float(c_levels.get(lvl, 0.0) or 0.0) - float(b_levels.get(lvl, 0.0) or 0.0), 6)
        for lvl in set(b_levels) | set(c_levels)
    }

    b_counts = baseline.get("counts") or {}
    c_counts = candidate.get("counts") or {}
    failed_deltas = {
        lvl: int((c_counts.get(lvl) or {}).get("failed", 0)) - int((b_counts.get(lvl) or {}).get("failed", 0))
        for lvl in set(b_counts) | set(c_counts)
    }

    b_dims = _dim_scores(baseline)
    c_dims = _dim_scores(candidate)
    dim_cmp: ArenaComparison | None = None
    regressed_dims: list[str] = []
    if b_dims or c_dims:
        dim_cmp = compare_versions(baseline_label, candidate_label, b_dims, c_dims)
        for slug, info in (dim_cmp.per_dimension or {}).items():
            delta = float(info.get("delta", 0.0))
            if delta < -dim_threshold:
                regressed_dims.append(slug)
        regressed_dims.sort()

    if total_delta < -total_threshold:
        reasons.append(
            f"total score regressed: {b_total:.4f} -> {c_total:.4f} (delta {total_delta:+.4f}, threshold {total_threshold})"
        )
    if pass_flip:
        reasons.append("overall_pass flipped: baseline pass -> candidate fail")
    if regressed_dims:
        reasons.append(f"dimension(s) regressed beyond threshold {dim_threshold}: {regressed_dims}")

    blocking = block_on_regression and bool(reasons)
    return RegressionResult(
        baseline_label=baseline_label,
        candidate_label=candidate_label,
        baseline_total=b_total,
        candidate_total=c_total,
        total_delta=total_delta,
        overall_pass_flip_to_fail=pass_flip,
        level_deltas=level_deltas,
        failed_count_deltas=failed_deltas,
        dimension_comparison=dim_cmp,
        regressed_dimensions=regressed_dims,
        blocking=blocking,
        reasons=reasons,
    )


def fetch_langfuse_baseline_report(
    *, limit: int = 2000, window_hours: int = 24 * 30, total_threshold: float = 0.7
) -> dict[str, Any] | None:
    """从 Langfuse 数据平面拉取近期评测分数，聚合成 baseline report。

    Langfuse 不可用或无数据时返回 ``None``，由调用方回退本地 snapshot 文件，
    保证离线/断网时 regression_gate 仍可运行。当前从逐条维度分聚合：
    ``total_score`` 为近期维度均值（估算口径），与本地 L1/L2/L3 加权口径可能
    存在差异，因此精确回归对比仍以本地 snapshot 为准；Langfuse 基线主要用于
    在线参考与跨环境基线对齐。

    ``total_threshold``：baseline ``overall_pass`` 的判定下限（维度等权均值口径），
    默认 0.7；编排层（regression_gate）应从 gate_config.regression.total_threshold
    传入以保持单一事实来源，消除硬编码魔法数字。此阈值口径（能力维度等权均值，维度数随
    SSoT EVAL_DIMENSIONS 演进，当前 17 维；历史快照多为 16 维）与主门禁
    gate_config.thresholds.overall（层级加权 total）不同，二者独立配置。
    """
    import datetime as _dt

    from agentportcore.evaluation import langfuse_client

    if not langfuse_client.langfuse_configured():
        return None
    from agentportcore.evaluation.dimensions import EVAL_DIMENSION_SLUGS

    slug_set = set(EVAL_DIMENSION_SLUGS)
    since = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=window_hours)
    scores = langfuse_client.fetch_scores(
        data_type="NUMERIC", limit=limit, from_timestamp=since
    )
    excluded_sources = {"locust"}
    excluded_levels = {"capacity"}
    by_slug: dict[str, list[float]] = {}
    for s in scores:
        name = s.get("name")
        value = s.get("value")
        if name not in slug_set or not isinstance(value, (int, float)):
            continue
        meta = s.get("metadata")
        if isinstance(meta, dict):
            if meta.get("source") in excluded_sources or meta.get("level") in excluded_levels:
                continue
        by_slug.setdefault(name, []).append(float(value))
    if not by_slug:
        return None
    dimensions = []
    vals = []
    for slug, vs in sorted(by_slug.items()):
        mean = round(sum(vs) / len(vs), 6)
        dimensions.append(
            {
                "slug": slug,
                "score": mean,
                "score_type": "numeric_0_1",
                "raw": mean,
                "count": len(vs),
            }
        )
        vals.append(mean)
    total = round(sum(vals) / len(vals), 4) if vals else 0.0
    return {
        "generated_at": time.time(),
        "total_score": total,
        "overall_pass": total >= total_threshold,
        "level_scores": {},
        "counts": {},
        "sample_count": {},
        "failures": [],
        "dimensions": dimensions,
        "data_source": {"authority": "langfuse", "role": "authoritative"},
    }


__all__ = ["RegressionResult", "compare_reports", "fetch_langfuse_baseline_report"]