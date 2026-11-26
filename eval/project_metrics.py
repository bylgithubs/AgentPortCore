"""项目目标权重与数据集标签维度（Project Metrics）。

定位：本模块是 **项目级目标权重** 与 **评测集样本标签维度（``dimension:<slug>``）**
的定义，仅服务于数据集样本的标签标注与覆盖度统计（``verify_dataset`` /
``drift_monitor`` / 样本生成脚本）。

注意与 :mod:`agentportcore.evaluation.dimensions` 严格区分，二者职责不同、slug
集合也不同，不可混用：

  - ``agentportcore.evaluation.dimensions``：SUT 运行时 **能力评测维度**（14 维，
    task_completion / tool_calling / orchestration_correctness ...），是 metric
    计算与评分归一化的单一事实来源，参与能力评分。
  - 本模块：**项目目标权重 + 数据集标签维度**（10 维），用于样本 ``dimension:<slug>``
    标签标注与覆盖度统计，**不参与能力评分计算**，runner 总分聚合不使用本模块权重。

十大项目目标维度及权重（权重和为 1.0）：

  | slug                  | 名称                        | 权重  |
  |-----------------------|-----------------------------|------:|
  | complex_problem       | 复杂问题处理能力            | 0.24 |
  | dynamic_replan        | 动态适应性与重规划能力      | 0.16 |
  | collaboration         | Agent 协同与冲突消解能力    | 0.12 |
  | security              | 安全性                      | 0.12 |
  | scale                 | 支持项目规模                | 0.10 |
  | token_cost            | Token 消耗成本              | 0.08 |
  | extensibility         | 可扩展性                    | 0.06 |
  | production_readiness  | 生产就绪度                  | 0.05 |
  | simplicity            | 架构简洁性                  | 0.04 |
  | official_stack        | 官方技术栈利用              | 0.03 |
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProjectMetric:
    slug: str
    name: str
    weight: float


PROJECT_METRICS: list[ProjectMetric] = [
    ProjectMetric("complex_problem", "复杂问题处理能力", 0.24),
    ProjectMetric("dynamic_replan", "动态适应性与重规划能力", 0.16),
    ProjectMetric("collaboration", "Agent 协同与冲突消解能力", 0.12),
    ProjectMetric("security", "安全性", 0.12),
    ProjectMetric("scale", "支持项目规模", 0.10),
    ProjectMetric("token_cost", "Token 消耗成本", 0.08),
    ProjectMetric("extensibility", "可扩展性", 0.06),
    ProjectMetric("production_readiness", "生产就绪度", 0.05),
    ProjectMetric("simplicity", "架构简洁性", 0.04),
    ProjectMetric("official_stack", "官方技术栈利用", 0.03),
]

PROJECT_METRIC_SLUGS: tuple[str, ...] = tuple(m.slug for m in PROJECT_METRICS)
PROJECT_METRIC_WEIGHTS: dict[str, float] = {m.slug: m.weight for m in PROJECT_METRICS}
PROJECT_METRIC_NAMES: dict[str, str] = {m.slug: m.name for m in PROJECT_METRICS}

# 向后兼容别名：旧代码 / 旧样本曾用这些名称，归一化到项目官方 slug。
_SLUG_ALIASES: dict[str, str] = {
    "executable": "complex_problem",
    "verify": "complex_problem",
    "context_handling": "complex_problem",
    "dynamic": "dynamic_replan",
    "resilience": "production_readiness",
    "memory": "collaboration",
    "protocol": "official_stack",
}


def normalize_project_metric(slug: str) -> str | None:
    """把任意维度标签归一化为项目官方 slug；无法识别返回 None。"""
    if not slug:
        return None
    slug = slug.strip().lower()
    if slug in PROJECT_METRIC_SLUGS:
        return slug
    return _SLUG_ALIASES.get(slug)


def dimension_tag(slug: str) -> str:
    """生成 ``dimension:<slug>`` 形式的标签（自动归一化）。"""
    norm = normalize_project_metric(slug)
    if norm is None:
        raise ValueError(f"unknown project metric: {slug!r}")
    return f"dimension:{norm}"


def dimensions_of_tags(tags: list[str]) -> list[str]:
    """从样本 tags 中提取去重、归一化后的项目官方维度 slug 列表。"""
    out: list[str] = []
    seen: set[str] = set()
    for tag in tags or []:
        if not isinstance(tag, str) or not tag.startswith("dimension:"):
            continue
        raw = tag.split(":", 1)[1]
        norm = normalize_project_metric(raw)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def coverage(counts: dict[str, int], min_per_dimension: int = 5) -> dict[str, object]:
    """计算维度覆盖情况：每维度样本数、达标维度数、覆盖率。"""
    per_dim: dict[str, int] = {}
    meeting_min = 0
    for slug in PROJECT_METRIC_SLUGS:
        n = int(counts.get(slug, 0))
        per_dim[slug] = n
        if n >= min_per_dimension:
            meeting_min += 1
    total_dims = len(PROJECT_METRIC_SLUGS)
    coverage_ratio = round(meeting_min / total_dims, 4) if total_dims else 0.0
    return {
        "per_dimension": per_dim,
        "dimensions_meeting_min": meeting_min,
        "total_dimensions": total_dims,
        "min_per_dimension": min_per_dimension,
        "coverage_ratio": coverage_ratio,
    }


__all__ = [
    "PROJECT_METRICS",
    "PROJECT_METRIC_NAMES",
    "PROJECT_METRIC_SLUGS",
    "PROJECT_METRIC_WEIGHTS",
    "ProjectMetric",
    "coverage",
    "dimension_tag",
    "dimensions_of_tags",
    "normalize_project_metric",
]