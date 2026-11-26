"""自研 DAG 结构差分 metric（官方无对应能力，仅做编排拓扑结构补充）。

Plan 的语义质量（逻辑/遵循/步骤效率）由 DeepEval 官方 trajectory 指标
（PlanQuality / PlanAdherence / StepEfficiency）覆盖；本模块仅补充
DAG 拓扑结构层的确定性差分（节点覆盖 / 波次 / 节点数），零 LLM、可复现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class GoldenTrace:
    trace_id: str
    query: str
    complexity_level: str
    primary_agent: str
    sub_agents: list[str] = field(default_factory=list)
    node_ids: list[str] = field(default_factory=list)
    waves: list[list[str]] = field(default_factory=list)
    node_count: int = 0
    wave_count: int = 0
    agents: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "query": self.query,
            "complexity_level": self.complexity_level,
            "primary_agent": self.primary_agent,
            "sub_agents": self.sub_agents,
            "node_ids": self.node_ids,
            "waves": self.waves,
            "node_count": self.node_count,
            "wave_count": self.wave_count,
            "agents": self.agents,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GoldenTrace:
        return cls(
            trace_id=data["trace_id"],
            query=data.get("query", ""),
            complexity_level=data.get("complexity_level", "L2"),
            primary_agent=data.get("primary_agent", "ChatbotAgent"),
            sub_agents=list(data.get("sub_agents") or []),
            node_ids=list(data.get("node_ids") or []),
            waves=[list(w) for w in (data.get("waves") or [])],
            node_count=int(data.get("node_count", 0)),
            wave_count=int(data.get("wave_count", 0)),
            agents=list(data.get("agents") or []),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class TraceDiffResult:
    trace_id: str
    passed: bool
    score: float
    node_coverage: float
    wave_count_diff: int
    node_count_diff: int
    details: dict[str, Any] = field(default_factory=dict)


def diff_traces(golden: GoldenTrace, current: GoldenTrace) -> TraceDiffResult:
    golden_set = set(golden.node_ids)
    current_set = set(current.node_ids)
    coverage = len(golden_set & current_set) / len(golden_set) if golden_set else 0.0

    wave_diff = abs(current.wave_count - golden.wave_count)
    node_diff = abs(current.node_count - golden.node_count)

    wave_match = 1.0 if wave_diff == 0 else 0.0
    node_count_ratio = node_diff / max(golden.node_count, 1)
    node_count_match = max(0.0, 1.0 - node_count_ratio)

    score = round(coverage * 0.5 + wave_match * 0.25 + node_count_match * 0.25, 4)
    passed = coverage >= 0.9 and wave_diff == 0 and node_diff == 0

    return TraceDiffResult(
        trace_id=golden.trace_id,
        passed=passed,
        score=score,
        node_coverage=round(coverage, 4),
        wave_count_diff=wave_diff,
        node_count_diff=node_diff,
        details={
            "golden_nodes": golden.node_ids,
            "current_nodes": current.node_ids,
            "golden_waves": golden.waves,
            "current_waves": current.waves,
        },
    )


__all__ = ["GoldenTrace", "TraceDiffResult", "diff_traces"]