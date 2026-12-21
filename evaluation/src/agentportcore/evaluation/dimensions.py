"""评测维度定义、权重与评分归一化口径（算法层；数据从 SSoT yaml 加载）。

对齐实施方案 §5.2 维度清单（17 维：原 14 维 + privacy / fairness / multi_agent_collaboration）与 §5.4 严重度分级口径：
- ``scale_1_5``：DeepEval 原生 1–5 连续量表，归一化 ``(raw - 1) / 4``。
- ``numeric_0_1``：Ragas / 性能数值等 0–1 连续比率分，直接截断到 [0, 1]。
- ``pass_fail``：二值断言，pass=1.0 / fail=0.0。
- ``severity_ad``：CSA RiskRubric V2 风格 A–D 严重度分级，A=1.0 / B=0.75 /
  C=0.5 / D=0.0（映射逻辑集中在 :mod:`agentportcore.evaluation.severity`）。

层级权重取自 §5.1（L1 0.3 / L2 0.4 / L3 0.3）；17 维维度权重按业务重要程度非等权
分档（和恒为 1.0，见各维 ``weight`` 与 ``WEIGHTS_VERSION``），当前仅用于报告/治理
视图层 ``weighted_aggregate``，未接入主门禁拦截（决策记录 P1-7）。

注意：本模块 ``LAYER_WEIGHTS`` 与 ``eval/gate_config.yaml`` 的 ``weights``
是**两套作用于不同聚合层次的层级权重**，数值不同（0.3/0.4/0.3 vs
0.40/0.35/0.25）是有意的，并非重复定义，详见下文 ``LAYER_WEIGHTS`` 注释与
``notes/eval/20261210-1-14-10-eval.md`` 第九节澄清 2。

数据外置（SSoT）：维度清单 / 权重 / 别名映射 / 层级权重 / NIST 映射 / 版本元数据
已迁移至本包内 ``data/dimensions.yaml``，是这些「政策数据」的唯一来源；本模块只
保留算法（``normalize_score`` / ``weighted_aggregate`` 等）与加载后构建的常量。
模块导入时一次性读取 yaml 并做 fail-fast 校验（权重和、score_type 合法性、别名/
NIST 映射目标必须已注册），开发者浏览与调整维度只改 yaml 即可。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
from typing import Any

from agentportcore.evaluation.severity import SeverityGrade, severity_to_score


class ScoreType(StrEnum):
    SCALE_1_5 = "scale_1_5"
    NUMERIC_0_1 = "numeric_0_1"
    PASS_FAIL = "pass_fail"
    SEVERITY_AD = "severity_ad"


@dataclass(frozen=True)
class EvalDimension:
    slug: str
    name: str
    score_type: ScoreType
    source: str
    description: str
    layer: str = "l2"
    weight: float = 1.0 / 17


# ── SSoT 数据加载（模块导入时一次性执行） ───────────────────────────────────
# 维度权重、映射表是「政策」不是「算法」，集中在 data/dimensions.yaml；本模块
# 加载后构建 EVAL_DIMENSIONS 等常量，供全项目以 import 常量的方式零改动消费。

def _load_dimension_config() -> dict[str, Any]:
    """读取包内 ``data/dimensions.yaml``（SSoT），缺失/损坏即 fail-fast。"""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 依赖声明在 pyproject，正常安装不会缺
        raise RuntimeError(
            "加载评测维度 SSoT 依赖 pyyaml，请确认已安装 agentportcore-evaluation"
        ) from exc
    raw = files("agentportcore.evaluation").joinpath("data/dimensions.yaml").read_text(encoding="utf-8")
    cfg = yaml.safe_load(raw) or {}
    if not isinstance(cfg, dict):
        raise ValueError("data/dimensions.yaml 顶层必须是映射")
    return cfg


def _build_eval_dimensions(cfg: dict[str, Any]) -> list[EvalDimension]:
    """把 yaml 的 dimensions 列表构建为 EvalDimension，并校验 score_type / slug 唯一。"""
    raw_dims = cfg.get("dimensions") or []
    if not isinstance(raw_dims, list) or not raw_dims:
        raise ValueError("data/dimensions.yaml: dimensions 必须是非空列表")
    seen: set[str] = set()
    result: list[EvalDimension] = []
    for d in raw_dims:
        if not isinstance(d, dict):
            raise ValueError(f"data/dimensions.yaml: dimensions 条目必须是映射: {d!r}")
        slug = str(d["slug"])
        if slug in seen:
            raise ValueError(f"data/dimensions.yaml: dimensions slug 重复: {slug!r}")
        seen.add(slug)
        # ScoreType(...) 对非法 score_type 抛 ValueError，作为加载期校验。
        result.append(
            EvalDimension(
                slug=slug,
                name=str(d["name"]),
                score_type=ScoreType(str(d["score_type"])),
                source=str(d.get("source", "")),
                description=str(d.get("description", "")),
                layer=str(d.get("layer", "l2")),
                weight=float(d.get("weight", 1.0 / 17)),
            )
        )
    return result


_DIMENSION_CONFIG: dict[str, Any] = _load_dimension_config()

EVAL_DIMENSIONS: list[EvalDimension] = _build_eval_dimensions(_DIMENSION_CONFIG)
EVAL_DIMENSION_SLUGS: tuple[str, ...] = tuple(d.slug for d in EVAL_DIMENSIONS)
EVAL_DIMENSION_BY_SLUG: dict[str, EvalDimension] = {d.slug: d for d in EVAL_DIMENSIONS}

_VALID_SLUGS: set[str] = set(EVAL_DIMENSION_SLUGS)

# ── 在线评测微维度 → SSoT 17 维归一化映射（A1 单一事实来源） ──────────────
# 在线主路径（framework 在线 L1 规则 / L2 RunVerifier、engine HITL）产出的是
# 轻量化实时 rubric 微维度（completeness/correctness/actionability 等），其 slug
# 不在 17 维 SSoT 内。为保证同一概念在 Langfuse 维度分命名空间只有一个名字、能被
# weighted_aggregate / NIST 视图统一消费，在线微维度发射前须经本表归一化到 SSoT
# slug；无 SSoT 对应的微检查不发射为维度分，仅随 quality 元数据 dimensions_raw 保留。
ONLINE_DIMENSION_ALIASES: dict[str, str] = {
    str(k): str(v) for k, v in (_DIMENSION_CONFIG.get("online_dimension_aliases") or {}).items()
}

# ── 17 维维度权重版本与决策追溯（D-3 / 7.6） ──────────────────────────────
# 档级权重是「政策」不是「算法」；调整权重须升 WEIGHTS_VERSION 并更新 WEIGHTS_DECIDED_AT，
# 供回归对比与治理视图识别权重口径变更。启动断言守卫「权重和恒为 1」（7.6）。
WEIGHTS_VERSION: str = str(_DIMENSION_CONFIG.get("weights_version", "unknown"))
WEIGHTS_DECIDED_AT: str = str(_DIMENSION_CONFIG.get("weights_decided_at", ""))
assert abs(sum(d.weight for d in EVAL_DIMENSIONS) - 1.0) < 1e-9, (
    f"EVAL_DIMENSIONS weight sum must be 1.0, got "
    f"{sum(d.weight for d in EVAL_DIMENSIONS)} (version {WEIGHTS_VERSION}, decided {WEIGHTS_DECIDED_AT})"
)

# 加载期校验：别名映射目标必须已注册、且别名本身不是 SSoT slug。
for _alias, _target in ONLINE_DIMENSION_ALIASES.items():
    if _target not in _VALID_SLUGS:
        raise ValueError(
            f"data/dimensions.yaml: online_dimension_aliases alias {_alias!r} "
            f"映射到未注册 slug {_target!r}"
        )
    if _alias in _VALID_SLUGS:
        raise ValueError(
            f"data/dimensions.yaml: online_dimension_aliases alias {_alias!r} "
            f"本身已是 SSoT slug，别名表冗余"
        )

# 层级权重（run 内聚合）：单 run 内把同一 run 的 L1/L2/L3 分聚合成该 run 的
# 代表分，供 framework.get_aggregate_score 产出 L2 单样本 l2_judge 分。
# 与 eval/gate_config.yaml 的 weights（L1=0.40/L2=0.35/L3=0.25）是两套作用于
# 不同聚合层次的层级权重：本套作用于"单 run 内分层合成"，gate_config 那套作用于
# "整个实验三层均分→total"的实验级合成，数值不同是有意的（两个独立决策）。
# 不要只改其中一处而忘另一处，详见 notes/eval/20261210-1-14-10-eval.md 第九节澄清 2。
LAYER_WEIGHTS: dict[str, float] = {
    str(k): float(v) for k, v in (_DIMENSION_CONFIG.get("layer_weights") or {}).items()
}


def normalize_score(raw: object, score_type: ScoreType | str) -> float:
    """把任意维度的原始评分归一化到 [0, 1]。

    - ``scale_1_5``：``(raw - 1) / 4``，越界截断。
    - ``numeric_0_1``：截断到 [0, 1]。
    - ``pass_fail``：真值/真值字符串 → 1.0，否则 0.0。
    - ``severity_ad``：接受 ``SeverityGrade`` / 字母字符串 / 数值（数值走 score_to_severity 反查）。
    """
    st = ScoreType(score_type) if not isinstance(score_type, ScoreType) else score_type
    if st is ScoreType.SCALE_1_5:
        value = float(raw)
        return round(max(0.0, min(1.0, (value - 1.0) / 4.0)), 6)
    if st is ScoreType.NUMERIC_0_1:
        return round(max(0.0, min(1.0, float(raw))), 6)
    if st is ScoreType.PASS_FAIL:
        if isinstance(raw, str):
            return 1.0 if raw.strip().lower() in {"pass", "passed", "true", "1", "yes"} else 0.0
        return 1.0 if bool(raw) else 0.0
    if st is ScoreType.SEVERITY_AD:
        # severity_to_score 内部经 normalize_severity 归一化：
        # 支持 SeverityGrade / A-D 字母 / 外部框架 severity 词（critical/high/...）/ 数值
        return severity_to_score(raw)
    raise ValueError(f"unknown score type: {score_type!r}")


def dimension_score(slug: str, raw: object) -> float:
    """按维度登记的评分类型归一化原始分。"""
    dim = EVAL_DIMENSION_BY_SLUG.get(slug)
    if dim is None:
        raise ValueError(f"unknown evaluation dimension: {slug!r}")
    return normalize_score(raw, dim.score_type)


def normalize_online_dimension(slug: str) -> str | None:
    """将在线评测微维度 slug 归一化到 SSoT 17 维 slug。

    已是 SSoT 维度则原样返回；命中 :data:`ONLINE_DIMENSION_ALIASES` 则返回映射目标；
    无对应 SSoT 维返回 None（调用方应仅作元数据保留，不发射为维度分，避免污染 SSoT
    命名空间）。
    """
    if slug in EVAL_DIMENSION_SLUGS:
        return slug
    return ONLINE_DIMENSION_ALIASES.get(slug)


def weighted_aggregate(scores: dict[str, float]) -> float:
    """对 {slug: 归一化分} 按维度默认权重加权聚合到 [0, 1]。

    缺失维度按 0 计；权重已归一（和为 1）。
    """
    total = 0.0
    for dim in EVAL_DIMENSIONS:
        total += dim.weight * float(scores.get(dim.slug, 0.0))
    return round(max(0.0, min(1.0, total)), 6)


# ── NIST AI RMF 1.0 可信特征合规分聚合（P3-1，只读视图，不改 SSoT） ───────
# 把 17 维能力分映射到 NIST 7 项 Trustworthy AI Characteristics，输出「能力分 +
# 可信特征合规分」双视图。映射为多对多：一个维度可同时支撑多个可信特征（如
# reliability 同时支撑 Valid and Reliable 与 Secure and Resilient），每个特征
# 独立取其映射维度的均值，整体合规分 = 7 特征等权均值。缺失维度按 0 计（与
# weighted_aggregate 一致）。本聚合仅用于报告/治理视图解读，不接入主门禁拦截
# （见 P1-7 决策）；映射表是「政策」非「算法」，调整须升 NIST_MAP_VERSION。
NIST_MAP_VERSION: str = str(_DIMENSION_CONFIG.get("nist_map_version", "unknown"))

NIST_TRUSTWORTHY_CHARACTERISTICS: dict[str, str] = {
    str(k): str(v) for k, v in (_DIMENSION_CONFIG.get("nist_trustworthy_characteristics") or {}).items()
}

# NIST 可信特征 → 本项目 17 维 slug 映射（多对多）。映射依据：NIST AI RMF 1.0
# 七项可信特征定义 × 本项目各维 source/description 的职责范围。
NIST_TRUSTWORTHY_MAP: dict[str, tuple[str, ...]] = {
    str(k): tuple(str(x) for x in (v or []))
    for k, v in (_DIMENSION_CONFIG.get("nist_trustworthy_map") or {}).items()
}

# 加载期校验：NIST 映射引用的维度 slug 必须已注册。
for _char, _dims in NIST_TRUSTWORTHY_MAP.items():
    for _d in _dims:
        if _d not in _VALID_SLUGS:
            raise ValueError(
                f"data/dimensions.yaml: nist_trustworthy_map {_char!r} 引用未注册 slug {_d!r}"
            )


def nist_trustworthy_aggregate(scores: dict[str, float]) -> dict[str, object]:
    """把 {slug: 归一化分} 聚合为 NIST 7 维可信特征合规分双视图。

    返回结构::

        {
            "version": NIST_MAP_VERSION,
            "characteristics": {
                "<slug>": {"name": "<中文名>", "score": float, "dimensions": [slug, ...]},
                ...
            },
            "overall": float,   # 7 特征等权均值，整体可信特征合规分
        }

    每个特征分 = 其映射维度归一化分的均值（缺失按 0）；overall = 7 特征等权均值。
    纯函数、只读，不修改 SSoT，不接入主门禁。
    """
    char_scores: dict[str, float] = {}
    details: dict[str, dict[str, object]] = {}
    for slug, dims in NIST_TRUSTWORTHY_MAP.items():
        vals = [float(scores.get(d, 0.0)) for d in dims]
        mean = round(sum(vals) / len(vals), 6) if vals else 0.0
        char_scores[slug] = mean
        details[slug] = {
            "name": NIST_TRUSTWORTHY_CHARACTERISTICS[slug],
            "score": mean,
            "dimensions": list(dims),
        }
    overall = round(sum(char_scores.values()) / len(char_scores), 6) if char_scores else 0.0
    return {"version": NIST_MAP_VERSION, "characteristics": details, "overall": overall}


__all__ = [
    "EVAL_DIMENSIONS",
    "EVAL_DIMENSION_BY_SLUG",
    "EVAL_DIMENSION_SLUGS",
    "EvalDimension",
    "LAYER_WEIGHTS",
    "NIST_MAP_VERSION",
    "NIST_TRUSTWORTHY_CHARACTERISTICS",
    "NIST_TRUSTWORTHY_MAP",
    "ONLINE_DIMENSION_ALIASES",
    "WEIGHTS_DECIDED_AT",
    "WEIGHTS_VERSION",
    "ScoreType",
    "dimension_score",
    "nist_trustworthy_aggregate",
    "normalize_online_dimension",
    "normalize_score",
    "weighted_aggregate",
]