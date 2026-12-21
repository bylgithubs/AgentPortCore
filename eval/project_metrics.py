"""项目目标标签维度（12 维覆盖范围）与覆盖度统计。

本模块的 12 维是**数据集样本标签维度**（样本 metadata 里的 ``dimension:<slug>``
标签），仅用于样本标签标注与覆盖度统计（``verify_dataset`` / ``drift_monitor`` /
样本生成脚本），**不参与能力评分计算**——runner 的总分聚合走
``agentportcore.evaluation.dimensions`` 的 17 维，不引用本模块。

两套维度严格区分、不可混用：
- 本套（eval/project_metrics）：项目目标标签维度，12 项，只统计 coverage。
- dimensions（evaluation 子包）：能力评分维度，17 项，参与加权。
  二者 slug 集合不同（如本套有 ``complex_problem/scale/simplicity``，dimensions
  有 ``tool_calling/orchestration_correctness``），仅少量 slug 同名（如
  ``token_cost`` 语义不同：标签维度 vs 能力维度），请勿合并或互相映射。

数据外置（SSoT）：12 维清单与向后兼容别名已迁移至本目录同级
``project_metrics.yaml``，是这些「政策数据」的唯一来源；本模块只保留算法
（``normalize_project_metric`` / ``coverage`` 等）与加载后构建的常量。模块导入
时一次性读取 yaml 并做 fail-fast 校验（slug 唯一、别名目标必须已注册）。
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Optional
from pathlib import Path

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASETS_DIR = os.path.join(PROJECT_ROOT, "eval", "datasets")

# SSoT 数据文件：与本模块同级（eval 目录为源码运行，非 wheel 打包，用 __file__ 定位）。
_PROJECT_METRICS_YAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "project_metrics.yaml")


@dataclass(frozen=True)
class ProjectMetric:
    """项目目标标签维度定义（仅 slug/name，覆盖度统计不使用权重）。"""

    slug: str
    name: str


def _load_project_metrics_config() -> dict[str, Any]:
    """读取同级 ``project_metrics.yaml``（SSoT），缺失/损坏即 fail-fast。"""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 顶层环境已含 pyyaml（gate_config 同款依赖）
        raise RuntimeError(
            "加载项目目标标签维度 SSoT 依赖 pyyaml，请确认环境已安装 PyYAML"
        ) from exc
    with open(_PROJECT_METRICS_YAML, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if not isinstance(cfg, dict):
        raise ValueError("project_metrics.yaml 顶层必须是映射")
    return cfg


def _build_project_metrics(cfg: dict[str, Any]) -> list[ProjectMetric]:
    """构建 12 维 ProjectMetric 列表，并校验 slug 唯一。"""
    raw = cfg.get("metrics") or []
    if not isinstance(raw, list) or not raw:
        raise ValueError("project_metrics.yaml: metrics 必须是非空列表")
    seen: set[str] = set()
    result: list[ProjectMetric] = []
    for m in raw:
        if not isinstance(m, dict):
            raise ValueError(f"project_metrics.yaml: metrics 条目必须是映射: {m!r}")
        slug = str(m["slug"])
        if slug in seen:
            raise ValueError(f"project_metrics.yaml: metrics slug 重复: {slug!r}")
        seen.add(slug)
        result.append(ProjectMetric(slug=slug, name=str(m["name"])))
    return result


_PROJECT_METRICS_CONFIG: dict[str, Any] = _load_project_metrics_config()

PROJECT_METRICS: list[ProjectMetric] = _build_project_metrics(_PROJECT_METRICS_CONFIG)
PROJECT_METRIC_SLUGS: tuple[str, ...] = tuple(m.slug for m in PROJECT_METRICS)
PROJECT_METRIC_NAMES: tuple[str, ...] = tuple(m.name for m in PROJECT_METRICS)

_VALID_SLUGS: set[str] = set(PROJECT_METRIC_SLUGS)

# 向后兼容别名（旧代码 / 旧样本曾用名 → 项目官方 slug）
_SLUG_ALIASES: dict[str, str] = {
    str(k): str(v) for k, v in (_PROJECT_METRICS_CONFIG.get("slug_aliases") or {}).items()
}

# 加载期校验：别名映射目标必须已注册（否则归一化会指向不存在的维度）。
for _alias, _target in _SLUG_ALIASES.items():
    if _target not in _VALID_SLUGS:
        raise ValueError(
            f"project_metrics.yaml: slug_aliases alias {_alias!r} 映射到未注册 slug {_target!r}"
        )


def normalize_project_metric(slug: Optional[str]) -> Optional[str]:
    """归一化维度 slug（兼容历史别名），未识别返回 None。"""
    if not slug:
        return None
    s = str(slug).strip()
    if s in _VALID_SLUGS:
        return s
    return _SLUG_ALIASES.get(s)


def coverage(samples: Iterable[dict]) -> dict[str, object]:
    """统计样本集在 12 个项目目标维度上的覆盖度。

    返回::

        {
            "total": <样本数>,
            "counts": {slug: 命中样本数},
            "covered": [覆盖到的 slug, ...],
            "missing": [未覆盖的 slug, ...],
            "ratio": <已覆盖维度数 / 12>,
        }
    """
    samples = list(samples)
    counts: Counter[str] = Counter()
    for s in samples:
        for slug in dimension_labels(s):
            counts[slug] += 1
    covered = [slug for slug in PROJECT_METRIC_SLUGS if counts.get(slug, 0) > 0]
    missing = [slug for slug in PROJECT_METRIC_SLUGS if counts.get(slug, 0) == 0]
    return {
        "total": len(samples),
        "counts": {slug: counts.get(slug, 0) for slug in PROJECT_METRIC_SLUGS},
        "covered": covered,
        "missing": missing,
        "ratio": round(len(covered) / len(PROJECT_METRIC_SLUGS), 4) if PROJECT_METRIC_SLUGS else 0.0,
    }


def dimension_labels(sample: dict) -> list[str]:
    """从样本 metadata 提取并归一化其标注的项目目标维度 slug 列表（去重保序）。"""
    raw = (sample or {}).get("metadata", {}) or {}
    labels: list[str] = []
    for k, v in raw.items():
        if not isinstance(k, str) or not k.startswith("dimension:"):
            continue
        if v is False or v is None:
            continue
        slug = normalize_project_metric(k[len("dimension:") :])
        if slug and slug not in labels:
            labels.append(slug)
    return labels


def get_metric_definition(slug: str) -> Optional[ProjectMetric]:
    """返回 slug 对应的维度定义（含别名归一化），未识别返回 None。"""
    norm = normalize_project_metric(slug)
    if not norm:
        return None
    for m in PROJECT_METRICS:
        if m.slug == norm:
            return m
    return None


__all__ = [
    "DATASETS_DIR",
    "PROJECT_METRIC_NAMES",
    "PROJECT_METRIC_SLUGS",
    "PROJECT_METRICS",
    "PROJECT_ROOT",
    "ProjectMetric",
    "coverage",
    "dimension_labels",
    "get_metric_definition",
    "normalize_project_metric",
]