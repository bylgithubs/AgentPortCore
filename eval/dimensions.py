"""兼容层（已迁移）：项目目标权重与数据集标签维度。

实现已迁入 :mod:`eval.project_metrics`。本模块仅做向后兼容再导出，**请勿在新
代码中引用**；新代码请直接使用 ``eval.project_metrics``。

职责说明（与 :mod:`agentportcore.evaluation.dimensions` 区分）：
  - ``agentportcore.evaluation.dimensions``：SUT 运行时 **能力评测维度**（14 维），
    metric 计算与评分归一化的单一事实来源。
  - 本模块 → :mod:`eval.project_metrics`：**项目目标权重 + 数据集标签维度**（10 维），
    仅用于样本 ``dimension:<slug>`` 标签标注与覆盖度统计，不参与能力评分。
"""

from __future__ import annotations

from eval.project_metrics import (  # noqa: F401
    PROJECT_METRICS,
    PROJECT_METRIC_NAMES,
    PROJECT_METRIC_SLUGS,
    PROJECT_METRIC_WEIGHTS,
    ProjectMetric,
    coverage,
    dimension_tag,
    dimensions_of_tags,
    normalize_project_metric,
)

# 旧符号名向后兼容别名：遗留代码 / 外部脚本可能仍引用这些名称。
PROJECT_DIMENSIONS = PROJECT_METRICS
DIMENSION_SLUGS = PROJECT_METRIC_SLUGS
DIMENSION_NAMES = PROJECT_METRIC_NAMES
DIMENSION_WEIGHTS = PROJECT_METRIC_WEIGHTS
normalize_dimension = normalize_project_metric

__all__ = [
    "DIMENSION_NAMES",
    "DIMENSION_SLUGS",
    "DIMENSION_WEIGHTS",
    "PROJECT_DIMENSIONS",
    "PROJECT_METRICS",
    "PROJECT_METRIC_NAMES",
    "PROJECT_METRIC_SLUGS",
    "PROJECT_METRIC_WEIGHTS",
    "ProjectMetric",
    "coverage",
    "dimension_tag",
    "dimensions_of_tags",
    "normalize_dimension",
    "normalize_project_metric",
]