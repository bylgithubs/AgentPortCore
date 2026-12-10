"""统一评测报告模型与序列化。

本模块是报告数据结构的单一事实来源。顶层 ``eval/report.py`` 仅做再导出，
避免 runner / scripts / fault_injector 各自维护一套模型。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from agentportcore.evaluation.severity import SeverityGrade


@dataclass
class SampleResult:
    sample_id: str
    level: str
    score: float
    passed: bool
    status: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class DimensionScore:
    """单个评测维度的评分结果（含原始分、归一化分、严重度与报告权重）。"""

    slug: str
    score_type: str
    raw: object
    score: float
    severity: SeverityGrade | None = None
    source: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    # 该维在 17 维能力分加权聚合中的权重（取自 EVAL_DIMENSIONS[slug].weight），
    # 仅用于报告/治理视图解读总分构成；主门禁聚合不读此字段（见 P1-7 决策）。
    weight: float = 0.0


@dataclass
class EvalReport:
    generated_at: float
    level_scores: dict[str, float]
    total_score: float
    overall_pass: bool
    counts: dict[str, dict[str, int]]
    sample_count: dict[str, int]
    failures: list[dict[str, Any]] = field(default_factory=list)
    dimensions: list[DimensionScore] = field(default_factory=list)
    # 统一质量视图三轴的「覆盖轴」与「漂移轴」，以及数据来源标注。
    # 均为只增字段，旧消费方按 key 读取时缺失即视为空，向后兼容。
    coverage: dict[str, Any] = field(default_factory=dict)
    drift: dict[str, dict] = field(default_factory=dict)
    data_source: dict[str, Any] = field(default_factory=dict)
    # 报告/治理视图：17 维能力分的显式最低分门槛判定结果（P1-4 决策 (a)）。
    # 仅用于 latest.json / 快照的报告解读，不参与主门禁拦截；主门禁只读 gate_config.weights。
    governance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["dimensions"] = [
            {
                "slug": d.slug,
                "score_type": d.score_type,
                "raw": d.raw,
                "score": d.score,
                "severity": d.severity.value if d.severity else None,
                "source": d.source,
                "details": d.details,
                "weight": d.weight,
            }
            for d in self.dimensions
        ]
        return data


__all__ = ["DimensionScore", "EvalReport", "SampleResult"]