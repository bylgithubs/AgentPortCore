"""兼容再导出：报告模型的单一事实来源已迁入 ``agentportcore.evaluation``。"""

from agentportcore.evaluation.report import DimensionScore, EvalReport, SampleResult

__all__ = ["DimensionScore", "EvalReport", "SampleResult"]
