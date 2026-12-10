"""scorer → 统一报告模型的接线层（Langfuse 主平台）。

把 :mod:`agentportcore.evaluation.scorers` 的 scorer 与
:mod:`agentportcore.evaluation.metrics.adapters` 薄适配层实际跑起来，
结果经 :func:`agentportcore.evaluation.dimensions.dimension_score` 归一化为
统一的 :class:`agentportcore.evaluation.report.DimensionScore`。

设计要点：
- 聚合函数 ``aggregate_judge_dimension`` / ``aggregate_adapter_dimension`` /
  ``aggregate_dimension_scores`` 是纯函数，可离线单测；真正调用 LLM-judge
  的部分由 ``config.available`` 门控，未启用时整体跳过，保证默认零外部依赖全绿。
- 归一化口径单一来源：所有最终分都走 ``dimension_score(slug, raw)``。
- ``map_judge_scores_to_raw`` 把 judge 0-1 分映射到维度声明的 raw 域
  （历史命名 ``map_deepeval_scores_to_raw`` 保留为别名以兼容既有测试/调用方，
  其语义已泛化为任意 0-1 judge scorer 结果）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from agentportcore.evaluation.dimensions import (
    EVAL_DIMENSION_BY_SLUG,
    ScoreType,
    dimension_score,
)
from agentportcore.evaluation.metrics.official.registry import build_adapter, is_scored_via_scorer, metric_kind
from agentportcore.evaluation.report import DimensionScore
from agentportcore.evaluation.scorers import run_scorers
from agentportcore.evaluation.scorers.base import clamp
from agentportcore.evaluation.severity import SeverityGrade, score_to_severity


@dataclass(frozen=True)
class _MetricResult:
    name: str
    score: float | None
    success: bool
    reason: str | None


def map_judge_scores_to_raw(slug: str, results: list[_MetricResult]) -> object:
    """把 judge 0-1 分映射到维度声明的 raw 域（归一前的原始值）。

    - ``pass_fail``：全部 metric 成功才算通过。
    - ``severity_ad``（safety）：取最差（最高风险）分映射为 A-D 分级。
    - ``scale_1_5``：0-1 均值映射回 1-5 域，round-trip 后还原为原始 0-1 分。
    - ``numeric_0_1``：直接取 0-1 均值。
    """
    dim = EVAL_DIMENSION_BY_SLUG[slug]
    scores = [r.score for r in results if r.score is not None]
    if not scores:
        return 0.0 if dim.score_type is not ScoreType.PASS_FAIL else False
    mean = sum(scores) / len(scores)
    if dim.score_type is ScoreType.PASS_FAIL:
        return all(r.success for r in results)
    if dim.score_type is ScoreType.SEVERITY_AD:
        # scorer 输出 0-1 质量分（1.0=最安全/最好，0.0=最危险/最差），与
        # score_to_severity 的输入语义一致；聚合取最差质量分映射为最严重等级。
        worst_quality = min(scores)
        return score_to_severity(worst_quality)
    if dim.score_type is ScoreType.SCALE_1_5:
        return 1.0 + 4.0 * max(0.0, min(1.0, mean))
    return max(0.0, min(1.0, mean))


# 向后兼容别名：历史上 judge 分由 DeepEval 产出，现泛化为任意 0-1 judge scorer 结果。
map_deepeval_scores_to_raw = map_judge_scores_to_raw


def aggregate_judge_dimension(slug: str, results: list[_MetricResult]) -> DimensionScore:
    """纯函数：把已测得的 judge 结果聚合为统一 DimensionScore（离线可测）。"""
    dim = EVAL_DIMENSION_BY_SLUG[slug]
    raw = map_judge_scores_to_raw(slug, results)
    score = dimension_score(slug, raw)
    severity = raw if isinstance(raw, SeverityGrade) else None
    breakdown = [
        {"name": r.name, "score": r.score, "success": r.success, "reason": r.reason} for r in results
    ]
    return DimensionScore(
        slug=slug,
        score_type=dim.score_type.value,
        raw=raw,
        score=score,
        severity=severity,
        source=dim.source,
        details={"metrics": breakdown},
        weight=dim.weight,
    )


# 向后兼容别名。
aggregate_deepeval_dimension = aggregate_judge_dimension


def aggregate_adapter_dimension(slug: str, adapter_result: Any) -> DimensionScore:
    """纯函数：把薄适配层的 AdapterResult 转为统一 DimensionScore（离线可测）。"""
    from agentportcore.evaluation.metrics.adapters.base import AdapterResult

    dim = EVAL_DIMENSION_BY_SLUG[slug]
    ar: AdapterResult = adapter_result
    score = dimension_score(slug, ar.severity if ar.severity is not None else ar.score)
    return DimensionScore(
        slug=slug,
        score_type=dim.score_type.value,
        raw=ar.severity if ar.severity is not None else ar.score,
        score=score,
        severity=ar.severity,
        source=ar.source or dim.source,
        details={"raw": ar.raw, **ar.details},
        weight=dim.weight,
    )


def aggregate_dimension_scores(per_sample: list[list[DimensionScore]]) -> list[DimensionScore]:
    """纯函数：把多条样本的 DimensionScore 聚合为每维一条（离线可测）。"""
    grouped: dict[str, list[DimensionScore]] = {}
    for sample_dims in per_sample:
        for ds in sample_dims:
            grouped.setdefault(ds.slug, []).append(ds)
    out: list[DimensionScore] = []
    for slug, dims in grouped.items():
        scores = [d.score for d in dims]
        mean = round(sum(scores) / len(scores), 6)
        dim = EVAL_DIMENSION_BY_SLUG.get(slug)
        severity = None
        if dim is not None and dim.score_type is ScoreType.SEVERITY_AD:
            graded = [d for d in dims if d.severity is not None]
            if graded:
                severity = min(graded, key=lambda d: d.score).severity
        out.append(
            DimensionScore(
                slug=slug,
                score_type=dims[0].score_type,
                raw=mean,
                score=mean,
                severity=severity,
                source=dims[0].source,
                details={"sample_count": len(dims)},
                weight=dim.weight if dim else 0.0,
            )
        )
    return out


def score_judge_dimension(
    slug: str,
    output: Any,
    expected: Any = None,
    context: dict[str, Any] | None = None,
) -> DimensionScore:
    """运行 Langfuse LLM-judge scorer 并聚合为 DimensionScore（需要 LLM 端点时由 scorer 内部门控）。"""
    raw_scores = run_scorers(output, expected, context, dimensions=[slug])
    value = raw_scores.get(slug)
    results = (
        [_MetricResult(name=slug, score=clamp(value), success=value is not None, reason=None)]
        if value is not None
        else [_MetricResult(name=slug, score=None, success=False, reason="skipped")]
    )
    return aggregate_judge_dimension(slug, results)


def score_adapter_dimension(slug: str, raw: dict[str, Any]) -> DimensionScore:
    """对薄适配维度消费 SUT 侧原始结果并归一化（纯离线）。"""
    adapter = build_adapter(slug)
    return aggregate_adapter_dimension(slug, adapter.measure(raw))


def score_dimensions_for_sample(
    *,
    slugs: list[str],
    input: str,
    actual_output: Any,
    expected_output: Any = None,
    context: list[str] | None = None,
    tools_called: list[str] | None = None,
    model: str | None = None,
    adapter_raw: dict[str, dict[str, Any]] | None = None,
) -> list[DimensionScore]:
    """对一条样本跑指定维度，返回统一 DimensionScore 列表。

    - ``langfuse_judge`` 维度经 scorer 运行（需 LLM 端点，未启用则 SKIPPED）。
    - ``adapter`` 维度从 ``adapter_raw[slug]`` 取 SUT 侧原始结果；未提供则跳过。
    - 单个维度异常被捕获并记为失败详情，不中断其他维度。
    """
    ctx: dict[str, Any] = {"input": input}
    if context:
        ctx["context"] = context
    if tools_called:
        ctx["tools_called"] = tools_called
    if adapter_raw:
        ctx["adapter_raw"] = adapter_raw
    if model:
        ctx["model"] = model

    results: list[DimensionScore] = []
    for slug in slugs:
        kind = metric_kind(slug)
        try:
            if is_scored_via_scorer(slug):
                ds = score_judge_dimension(slug, actual_output, expected_output, ctx)
                if ds.score is not None or ds.details.get("metrics"):
                    results.append(ds)
            elif kind == "adapter":
                raw = (adapter_raw or {}).get(slug)
                if raw is None:
                    continue
                results.append(score_adapter_dimension(slug, raw))
            else:
                continue
        except Exception as exc:  # noqa: BLE001
            dim = EVAL_DIMENSION_BY_SLUG.get(slug)
            results.append(
                DimensionScore(
                    slug=slug,
                    score_type=dim.score_type.value if dim else "unknown",
                    raw=None,
                    score=0.0,
                    source=(dim.source if dim else kind),
                    details={"error": str(exc)[:200]},
                    weight=(dim.weight if dim else 0.0),
                )
            )
    return results


def emit_dimension_scores(
    sample_id: str,
    dims: list[DimensionScore],
    *,
    level: str = "l2",
    extra_metadata: Mapping[str, Any] | None = None,
) -> int:
    """把一条样本的维度分 best-effort 镜像发射到 Langfuse 数据平面。

    所有维度分（judge / adapter / specialist）产出后都应经此入口落库，
    作为分数写入数据平面的单一事实来源路径。Langfuse 未配置时返回 0（no-op），
    不阻断本地评测。``flush`` 由调用方在批量发射结束后统一触发。
    """
    from agentportcore.evaluation import langfuse_client

    if not langfuse_client.langfuse_configured():
        return 0
    n = 0
    for ds in dims:
        if ds.score is None:
            continue
        if langfuse_client.emit_dimension_score(
            run_id=sample_id,
            slug=ds.slug,
            value=float(ds.score),
            level=level,
            sample_id=sample_id,
            extra_metadata=extra_metadata,
        ):
            n += 1
    return n


__all__ = [
    "aggregate_adapter_dimension",
    "aggregate_dimension_scores",
    "aggregate_judge_dimension",
    "emit_dimension_scores",
    "map_judge_scores_to_raw",
    "score_adapter_dimension",
    "score_dimensions_for_sample",
    "score_judge_dimension",
]