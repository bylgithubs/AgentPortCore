"""[DEPRECATED 2026-11-04] complexity_estimator — 转发到 orchestrator/complexity_evaluator.

旧的自研 keyword-based ComplexityEstimator 已被实施方案的
orchestrator.complexity_evaluator.ComplexityEvaluator (LLM-based) 替代.

本文件仅保留类名别名以兼容现有 import.
"""
from __future__ import annotations

import warnings

from agentportcore.engine.orchestrator.complexity_evaluator import (
    ComplexityAssessment as _NewComplexityAssessment,
)
from agentportcore.engine.orchestrator.complexity_evaluator import (
    ComplexityEvaluator as _NewComplexityEvaluator,
)


class ComplexityAssessment(_NewComplexityAssessment):
    """兼容旧接口的 ComplexityAssessment — 指向新 orchestrator 定义."""


class ComplexityEstimator(_NewComplexityEvaluator):
    """旧 ComplexityEstimator 类名别名 — 指向新 ComplexityEvaluator."""

    def __init__(self, *args, **kwargs):
        warnings.warn(
            "[DEPRECATED] ComplexityEstimator is replaced by orchestrator.ComplexityEvaluator. "
            "Use agentportcore.engine.orchestrator.ComplexityEvaluator directly.",
            DeprecationWarning, stacklevel=2,
        )
        super().__init__(*args, **kwargs)


__all__ = ["ComplexityAssessment", "ComplexityEstimator"]
