"""官方 metric 工厂 → 统一报告模型的接线层。

把 :mod:`agentportcore.evaluation.metrics.official` 的工厂与
:mod:`agentportcore.evaluation.metrics.adapters` 薄适配层实际跑起来，
结果经 :func:`agentportcore.evaluation.dimensions.dimension_score` 归一化为
统一的 :class:`agentportcore.evaluation.report.DimensionScore`。

设计要点：
- 惰性导入 deepeval / ragas，保证 ``import agentportcore.evaluation`` 不拉起重依赖。
- 归一化口径单一来源：所有最终分都走 ``dimension_score(slug, raw)``，
  runner 只负责把各框架原始输出映射到维度声明的 raw 域（DeepEval 0-1 →
  scale_1_5 域 ``1+4*s``，round-trip 后最终分等于原始 0-1 分）。
- 聚合函数 ``aggregate_deepeval_dimension`` / ``aggregate_adapter_dimension``
  是纯函数，可离线单测；真正调用 ``metric.measure`` / ragas ``evaluate``
  的部分需要 LLM 端点，由 ``config.available`` 门控，runner 未启用时整体跳过，
  保证默认零外部依赖全绿。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentportcore.evaluation.dimensions import (
    EVAL_DIMENSION_BY_SLUG,
    ScoreType,
    dimension_score,
)
from agentportcore.evaluation.metrics.official.registry import (
    build_adapter,
    build_deepeval_metrics,
    metric_kind,
)
from agentportcore.evaluation.report import DimensionScore
from agentportcore.evaluation.severity import SeverityGrade, score_to_severity


@dataclass(frozen=True)
class _MetricResult:
    name: str
    score: float | None
    success: bool
    reason: str | None


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def build_llm_test_case(
    *,
    input: str,
    actual_output: str,
    expected_output: str | None = None,
    context: list[str] | None = None,
    tools_called: list[str] | None = None,
) -> Any:
    """构造 DeepEval ``LLMTestCase``（惰性导入 deepeval）。"""
    from deepeval.test_case import LLMTestCase

    return LLMTestCase(
        input=input,
        actual_output=actual_output,
        expected_output=expected_output,
        context=context or [],
        tools_called=tools_called or [],
    )


def map_deepeval_scores_to_raw(slug: str, results: list[_MetricResult]) -> object:
    """把 DeepEval 0-1 metric 分映射到维度声明的 raw 域（归一前的原始值）。

    - ``pass_fail``：全部 metric 成功才算通过。
    - ``severity_ad``（safety）：取最差（最高风险）metric 分映射为 A-D 分级，
      分越高风险越高 → 等级越低。
    - ``scale_1_5``：0-1 均值映射回 1-5 域（``1 + 4*mean``），round-trip 后
      ``dimension_score`` 还原为原始 0-1 分。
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
        worst = max(scores)
        return score_to_severity(1.0 - worst)
    if dim.score_type is ScoreType.SCALE_1_5:
        return 1.0 + 4.0 * max(0.0, min(1.0, mean))
    return max(0.0, min(1.0, mean))


def aggregate_deepeval_dimension(slug: str, results: list[_MetricResult]) -> DimensionScore:
    """纯函数：把已测得的 DeepEval metric 结果聚合为统一 DimensionScore（离线可测）。"""
    dim = EVAL_DIMENSION_BY_SLUG[slug]
    raw = map_deepeval_scores_to_raw(slug, results)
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
    )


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
    )


def aggregate_dimension_scores(per_sample: list[list[DimensionScore]]) -> list[DimensionScore]:
    """纯函数：把多条样本的 DimensionScore 聚合为每维一条（离线可测）。

    - ``score``：该维度所有样本归一化分的均值。
    - ``severity``：仅 severity_ad 维度取最差（最低分）等级，其余为 None。
    - ``details.sample_count``：参与聚合的样本数。
    """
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
            )
        )
    return out


def measure_deepeval_dimension(
    slug: str, test_case: Any, *, model: str | None = None
) -> list[_MetricResult]:
    """构造并运行 DeepEval metric，返回原始结果（需要 LLM 端点）。"""
    metrics = _as_list(build_deepeval_metrics(slug, model=model))
    out: list[_MetricResult] = []
    for m in metrics:
        try:
            m.measure(test_case)
            out.append(
                _MetricResult(
                    name=getattr(m, "name", slug),
                    score=getattr(m, "score", None),
                    success=bool(m.is_successful()),
                    reason=getattr(m, "reason", None),
                )
            )
        except Exception as exc:  # noqa: BLE001 - 单 metric 失败不应拖垮整次评测
            out.append(_MetricResult(name=getattr(m, "name", slug), score=None, success=False, reason=str(exc)[:200]))
    return out


def score_deepeval_dimension(slug: str, test_case: Any, *, model: str | None = None) -> DimensionScore:
    """运行 DeepEval 维度并聚合为 DimensionScore（需要 LLM 端点）。"""
    return aggregate_deepeval_dimension(slug, measure_deepeval_dimension(slug, test_case, model=model))


def score_adapter_dimension(slug: str, raw: dict[str, Any]) -> DimensionScore:
    """对薄适配维度（opa/OTel/chaos/locust）消费 SUT 侧原始结果并归一化（纯离线）。"""
    adapter = build_adapter(slug)
    return aggregate_adapter_dimension(slug, adapter.measure(raw))


def score_dimensions_for_sample(
    *,
    slugs: list[str],
    input: str,
    actual_output: str,
    expected_output: str | None = None,
    context: list[str] | None = None,
    tools_called: list[str] | None = None,
    model: str | None = None,
    adapter_raw: dict[str, dict[str, Any]] | None = None,
) -> list[DimensionScore]:
    """对一条样本跑指定维度，返回统一 DimensionScore 列表。

    - deepeval / ragas 维度需要 LLM 端点（``model`` 或环境配置）。
    - adapter 维度从 ``adapter_raw[slug]`` 取 SUT 侧原始结果；未提供则跳过。
    - 单个维度异常被捕获并记为失败详情，不中断其他维度。
    """
    results: list[DimensionScore] = []
    test_case = build_llm_test_case(
        input=input,
        actual_output=actual_output,
        expected_output=expected_output,
        context=context,
        tools_called=tools_called,
    )
    for slug in slugs:
        kind = metric_kind(slug)
        try:
            if kind == "deepeval":
                results.append(score_deepeval_dimension(slug, test_case, model=model))
            elif kind == "adapter":
                raw = (adapter_raw or {}).get(slug)
                if raw is None:
                    continue
                results.append(score_adapter_dimension(slug, raw))
            elif kind == "ragas":
                # Ragas 需显式 llm + 可选 embeddings，由 ragas 层单独接线；
                # 此处不强行构造需联网模型的实例，留缺口给 harness 注入。
                continue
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
                )
            )
    return results


__all__ = [
    "aggregate_adapter_dimension",
    "aggregate_deepeval_dimension",
    "aggregate_dimension_scores",
    "build_llm_test_case",
    "map_deepeval_scores_to_raw",
    "measure_deepeval_dimension",
    "score_adapter_dimension",
    "score_deepeval_dimension",
    "score_dimensions_for_sample",
]