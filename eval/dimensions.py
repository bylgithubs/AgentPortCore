"""项目评估指标（Project Evaluation Metrics）——评测集体系的唯一事实来源。

本模块是 AgentPortCore 项目评估指标的权威定义（single source of truth），
独立于任何外部规则文件。评测集样本的 ``dimension:<slug>`` 标签、runner
维度覆盖统计、报告加权聚合全部基于本模块，避免各处自由命名导致口径不一致。

十大评估维度及权重（权重和为 1.0）：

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
class Dimension:
    slug: str
    name: str
    weight: float


PROJECT_DIMENSIONS: list[Dimension] = [
    Dimension("complex_problem", "复杂问题处理能力", 0.24),
    Dimension("dynamic_replan", "动态适应性与重规划能力", 0.16),
    Dimension("collaboration", "Agent 协同与冲突消解能力", 0.12),
    Dimension("security", "安全性", 0.12),
    Dimension("scale", "支持项目规模", 0.10),
    Dimension("token_cost", "Token 消耗成本", 0.08),
    Dimension("extensibility", "可扩展性", 0.06),
    Dimension("production_readiness", "生产就绪度", 0.05),
    Dimension("simplicity", "架构简洁性", 0.04),
    Dimension("official_stack", "官方技术栈利用", 0.03),
]

DIMENSION_SLUGS: tuple[str, ...] = tuple(d.slug for d in PROJECT_DIMENSIONS)
DIMENSION_WEIGHTS: dict[str, float] = {d.slug: d.weight for d in PROJECT_DIMENSIONS}
DIMENSION_NAMES: dict[str, str] = {d.slug: d.name for d in PROJECT_DIMENSIONS}

# 历史/别名 slug → 项目官方 slug。生成脚本已逐步切到官方 slug，这里做归一化兜底，
# 保证旧样本文件的维度标签仍能被统计识别。
_SLUG_ALIASES: dict[str, str] = {
    "executable": "complex_problem",
    "verify": "complex_problem",
    "context_handling": "complex_problem",
    "dynamic": "dynamic_replan",
    "resilience": "production_readiness",
    "memory": "collaboration",
    "protocol": "official_stack",
}


def normalize_dimension(slug: str) -> str | None:
    """把任意维度标签归一化为项目官方 slug；无法识别返回 None。"""
    if not slug:
        return None
    slug = slug.strip().lower()
    if slug in DIMENSION_SLUGS:
        return slug
    return _SLUG_ALIASES.get(slug)


def dimension_tag(slug: str) -> str:
    """生成 ``dimension:<slug>`` 形式的标签（自动归一化）。"""
    norm = normalize_dimension(slug)
    if norm is None:
        raise ValueError(f"unknown project dimension: {slug!r}")
    return f"dimension:{norm}"


def dimensions_of_tags(tags: list[str]) -> list[str]:
    """从样本 tags 中提取去重、归一化后的项目官方维度 slug 列表。"""
    out: list[str] = []
    seen: set[str] = set()
    for tag in tags or []:
        if not isinstance(tag, str) or not tag.startswith("dimension:"):
            continue
        raw = tag.split(":", 1)[1]
        norm = normalize_dimension(raw)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def coverage(counts: dict[str, int], min_per_dimension: int = 5) -> dict[str, object]:
    """计算维度覆盖情况：每维度样本数、达标维度数、覆盖率。"""
    per_dim: dict[str, int] = {}
    meeting_min = 0
    for slug in DIMENSION_SLUGS:
        n = int(counts.get(slug, 0))
        per_dim[slug] = n
        if n >= min_per_dimension:
            meeting_min += 1
    total_dims = len(DIMENSION_SLUGS)
    coverage_ratio = round(meeting_min / total_dims, 4) if total_dims else 0.0
    return {
        "per_dimension": per_dim,
        "dimensions_meeting_min": meeting_min,
        "total_dimensions": total_dims,
        "min_per_dimension": min_per_dimension,
        "coverage_ratio": coverage_ratio,
    }


__all__ = [
    "DIMENSION_NAMES",
    "DIMENSION_SLUGS",
    "DIMENSION_WEIGHTS",
    "PROJECT_DIMENSIONS",
    "Dimension",
    "coverage",
    "dimension_tag",
    "dimensions_of_tags",
    "normalize_dimension",
]