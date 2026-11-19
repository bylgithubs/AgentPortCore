"""评测结果数据结构（runner 与 fault_injector 共享，避免循环导入）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class SampleResult:
    sample_id: str
    level: str
    score: float
    passed: bool
    status: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvalReport:
    generated_at: float
    level_scores: dict[str, float]
    total_score: float
    overall_pass: bool
    counts: dict[str, dict[str, int]]
    sample_count: dict[str, int]
    failures: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
