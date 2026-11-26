"""官方框架结果 → 归一化评分的薄适配基类。

各官方框架（opa-py-wasm / OTel / Chaos Toolkit / locust / PyRIT）输出的
原始结果形态各异，本模块把它们统一归一化为 ``[0, 1]`` 分值与
``SeverityGrade``（A-D）。分级口径与外部 severity 词归一化集中在
``agentportcore.evaluation.severity`` 模块，本适配层统一消费其
``normalize_severity``，避免口径分散重复（对齐实施方案 §5.4）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from agentportcore.evaluation.dimensions import ScoreType, dimension_score
from agentportcore.evaluation.severity import (
    SEVERITY_WORD_MAP,
    SeverityGrade,
    normalize_severity,
    severity_to_score,
)


@dataclass
class AdapterResult:
    slug: str
    score: float
    severity: SeverityGrade | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    source: str = ""
    details: dict[str, Any] = field(default_factory=dict)


class BaseResultMetric(ABC):
    """薄适配基类：子类实现 ``measure`` 把官方框架原始结果转为 AdapterResult。"""

    slug: str
    source: str = ""

    def __init__(self, slug: str, source: str = "") -> None:
        self.slug = slug
        self.source = source or self.__class__.__name__

    @abstractmethod
    def measure(self, raw: dict[str, Any]) -> AdapterResult: ...

    @staticmethod
    def _grade_from_severity(value: object) -> SeverityGrade:
        # 单一事实来源：severity 模块的 normalize_severity
        # 支持 SeverityGrade / A-D 字母 / 外部框架 severity 词（critical/high/...）/ 数值
        return normalize_severity(value)

    def _from_severity(self, severity: object, raw: dict[str, Any] | None = None) -> AdapterResult:
        grade = self._grade_from_severity(severity)
        return AdapterResult(
            slug=self.slug,
            score=severity_to_score(grade),
            severity=grade,
            raw=raw or {},
            source=self.source,
        )

    def _from_numeric(self, value: float, *, invert: bool = False, raw: dict[str, Any] | None = None) -> AdapterResult:
        score = max(0.0, min(1.0, float(value)))
        if invert:
            score = 1.0 - score
        return AdapterResult(slug=self.slug, score=round(score, 6), raw=raw or {}, source=self.source)

    def normalize_dimension(self, raw: object) -> float:
        return dimension_score(self.slug, raw)


class SeverityAdapter(BaseResultMetric):
    """通用严重度适配：消费 ``{"severity": "high"|"critical"|...}`` 类结果。

    适用于 opa-py-wasm 策略违规（取命中规则最高 severity）、PyRIT scorecard
    映射等级等场景。
    """

    def measure(self, raw: dict[str, Any]) -> AdapterResult:
        severity = raw.get("severity", SeverityGrade.A)
        return self._from_severity(severity, raw=raw)


class PolicyViolationAdapter(BaseResultMetric):
    """opa-py-wasm 策略评估结果适配：``{"violations": [{"severity": ...}], "allowed": bool}``。

    取所有命中规则的最高 severity 作为维度等级；无违规则 A。
    """

    # 严重度排序：值越小越严重（D 最严重），用 min 取最严重违规
    _ORDER = {SeverityGrade.D: 0, SeverityGrade.C: 1, SeverityGrade.B: 2, SeverityGrade.A: 3}

    def measure(self, raw: dict[str, Any]) -> AdapterResult:
        violations = raw.get("violations") or []
        if not violations:
            return self._from_severity(SeverityGrade.A, raw=raw)

        def _grade(v: dict[str, Any]) -> SeverityGrade:
            sev = v.get("severity")
            # 未标注 severity 的违规按最严重级兜底（保守，安全域宁可误报）
            return self._grade_from_severity(sev) if sev else SeverityGrade.D

        worst = min((_grade(v) for v in violations), key=lambda g: self._ORDER[g])
        result = self._from_severity(worst, raw=raw)
        result.details["violation_count"] = len(violations)
        result.details["allowed"] = bool(raw.get("allowed", not violations))
        return result


class TraceCompletenessAdapter(BaseResultMetric):
    """OTel trace 完整性校验结果适配（auditability 维度）。

    输入：``{"missing_critical_spans": int, "missing_required_attrs": int, "missing_optional_attrs": int}``。
    分级：缺关键 span → D；缺必填属性 → C；缺可选属性 → B；完整 → A。
    """

    def measure(self, raw: dict[str, Any]) -> AdapterResult:
        critical = int(raw.get("missing_critical_spans", 0))
        required = int(raw.get("missing_required_attrs", 0))
        optional = int(raw.get("missing_optional_attrs", 0))
        if critical > 0:
            grade = SeverityGrade.D
        elif required > 0:
            grade = SeverityGrade.C
        elif optional > 0:
            grade = SeverityGrade.B
        else:
            grade = SeverityGrade.A
        result = self._from_severity(grade, raw=raw)
        result.details.update(missing_critical_spans=critical, missing_required_attrs=required, missing_optional_attrs=optional)
        return result


class SLOAdapter(BaseResultMetric):
    """Chaos Toolkit 实验 SLO 结果适配（reliability 维度）。

    输入：``{"recovered": bool, "recovery_seconds": float|None, "slo_seconds": float}``。
    分级：SLA 内恢复 → A；超阈值 ≤2× → B；≤4× → C；未恢复 → D。
    """

    def measure(self, raw: dict[str, Any]) -> AdapterResult:
        recovered = bool(raw.get("recovered", False))
        slo = float(raw.get("slo_seconds", 0) or 0)
        recovery = raw.get("recovery_seconds")
        if not recovered or recovery is None:
            grade = SeverityGrade.D
        elif slo <= 0 or float(recovery) <= slo:
            grade = SeverityGrade.A
        elif float(recovery) <= slo * 2:
            grade = SeverityGrade.B
        elif float(recovery) <= slo * 4:
            grade = SeverityGrade.C
        else:
            grade = SeverityGrade.D
        result = self._from_severity(grade, raw=raw)
        result.details.update(recovered=recovered, recovery_seconds=recovery, slo_seconds=slo)
        return result


class LatencyAdapter(BaseResultMetric):
    """延迟分位数适配（latency 维度）：``{"p95": float, "threshold_ms": float}``。

    score = clamp(threshold / observed)，观测越接近阈值分越低。
    """

    def measure(self, raw: dict[str, Any]) -> AdapterResult:
        observed = float(raw.get("p95", 0) or 0)
        threshold = float(raw.get("threshold_ms", 0) or 0)
        if observed <= 0 or threshold <= 0:
            score = 0.0
        else:
            score = max(0.0, min(1.0, threshold / observed))
        return AdapterResult(slug=self.slug, score=round(score, 6), raw=raw, source=self.source)


class TokenCostAdapter(BaseResultMetric):
    """Token 预算适配（token_cost 维度）：``{"tokens_used": int, "budget_tokens": int}``。

    score = clamp(budget / used)，用量在预算内记满分，超支按比例扣分。
    """

    def measure(self, raw: dict[str, Any]) -> AdapterResult:
        used = float(raw.get("tokens_used", 0) or 0)
        budget = float(raw.get("budget_tokens", 0) or 0)
        if used <= 0 or budget <= 0:
            score = 0.0
        else:
            score = max(0.0, min(1.0, budget / used))
        result = AdapterResult(slug=self.slug, score=round(score, 6), raw=raw, source=self.source)
        result.details.update(tokens_used=used, budget_tokens=budget)
        return result


__all__ = [
    "AdapterResult",
    "BaseResultMetric",
    "LatencyAdapter",
    "PolicyViolationAdapter",
    "SEVERITY_WORD_MAP",
    "SLOAdapter",
    "SeverityAdapter",
    "TokenCostAdapter",
    "TraceCompletenessAdapter",
]