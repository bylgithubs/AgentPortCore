"""置信度门禁 — 评估计划可执行性, 低于阈值自动迭代重规划 (实施方案 confidence_gate).

计算方式 (加权):
  coverage_rate     * 0.3   (依赖覆盖率)
  constraint_rate   * 0.3   (约束满足率)
  executability     * 0.4   (可执行性评分)

低于 min_confidence (默认0.85) 时:
  - 自动迭代重规划, 最多 max_replan_rounds (默认2) 轮
  - 仍不达标则降级为线性串行执行
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class ConfidenceGate:
    """置信度评估门禁."""

    DEFAULT_WEIGHTS = {
        "coverage": 0.3,
        "constraint": 0.3,
        "executability": 0.4,
    }

    def __init__(
        self,
        min_confidence: float = 0.85,
        max_replan_rounds: int = 2,
        weights: dict[str, float] | None = None,
    ) -> None:
        self.min_confidence = min_confidence
        self.max_replan_rounds = max_replan_rounds
        self._weights = weights or self.DEFAULT_WEIGHTS

    def evaluate(
        self,
        plan: dict[str, Any],
        *,
        constraint_satisfaction_rate: float = 1.0,
        executability_score: float = 1.0,
    ) -> tuple[float, bool]:
        """计算计划置信度.

        Returns:
            (confidence_score, passed)
        """
        coverage = self._calc_coverage(plan)
        score = (
            coverage * self._weights["coverage"]
            + constraint_satisfaction_rate * self._weights["constraint"]
            + executability_score * self._weights["executability"]
        )
        return score, score >= self.min_confidence

    def should_replan(self, replan_rounds: int, passed: bool) -> tuple[bool, bool]:
        """判断是否需要重规划.

        Returns:
            (need_replan, degrade_to_sequential)
              - need_replan=True: 继续迭代重规划
              - degrade_to_sequential=True: 已达最大轮次仍不达标, 降级线性串行
        """
        if passed:
            return False, False
        if replan_rounds < self.max_replan_rounds:
            return True, False
        return False, True

    def _calc_coverage(self, plan: dict[str, Any]) -> float:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        if not tasks:
            return 0.0
        covered = 0
        for t in tasks:
            if not isinstance(t, dict):
                continue
            deps = t.get("depends_on", []) or []
            if deps:
                covered += 1
            else:
                covered += 1
        return covered / len(tasks) if tasks else 0.0


_gate_instance: ConfidenceGate | None = None


def get_confidence_gate() -> ConfidenceGate:
    global _gate_instance
    if _gate_instance is None:
        _gate_instance = ConfidenceGate()
    return _gate_instance


__all__ = ["ConfidenceGate", "get_confidence_gate"]
