"""标注者间一致性（Cohen's kappa）度量。

纯算法，不依赖任何数据模型；顶层 ``eval/agreement.py`` 的 L3 样本适配层
从本模块导入 ``cohen_kappa``，避免评测内核反向依赖数据集 schema。
用于 L3 人工评审集双人交叉评审一致性度量（终态验收 κ ≥ 0.7）。
"""

from __future__ import annotations

from collections.abc import Sequence

KAPPA_THRESHOLD = 0.7


def cohen_kappa(labels_a: Sequence[object], labels_b: Sequence[object]) -> float | None:
    if len(labels_a) != len(labels_b) or not labels_a:
        return None
    n = len(labels_a)
    cats = sorted({labels_a[i] for i in range(n)} | {labels_b[i] for i in range(n)})
    if len(cats) < 2:
        return None
    idx = {c: i for i, c in enumerate(cats)}
    k = len(cats)
    matrix = [[0] * k for _ in range(k)]
    for i in range(n):
        matrix[idx[labels_a[i]]][idx[labels_b[i]]] += 1
    po = sum(matrix[i][i] for i in range(k)) / n
    row_totals = [sum(row) for row in matrix]
    col_totals = [sum(matrix[r][c] for r in range(k)) for c in range(k)]
    pe = sum(row_totals[i] * col_totals[i] for i in range(k)) / (n * n)
    if pe >= 1.0:
        return None
    return round((po - pe) / (1.0 - pe), 4)


def _quality_bucket(score: object) -> str:
    value = float(score or 0.0)
    if value >= 0.8:
        return "good"
    if value >= 0.5:
        return "fair"
    return "poor"


def reviewer_agreement(
    pairs: Sequence[tuple[bool, bool, float, float]],
) -> dict[str, object]:
    """从已抽取的评审对计算一致性。

    pairs: 每个元素为 ``(rater_a_passed, rater_b_passed, rater_a_quality, rater_b_quality)``。
    """
    if not pairs:
        return {"available": False, "reason": "no reviewer pairs in golden samples"}
    kappa_passed = cohen_kappa([p[0] for p in pairs], [p[1] for p in pairs])
    kappa_quality = cohen_kappa([_quality_bucket(p[2]) for p in pairs], [_quality_bucket(p[3]) for p in pairs])
    return {
        "available": True,
        "sample_count": len(pairs),
        "kappa_passed": kappa_passed,
        "kappa_quality_bucket": kappa_quality,
        "min_required": KAPPA_THRESHOLD,
        "pass_kappa_passed": (kappa_passed or 0.0) >= KAPPA_THRESHOLD,
    }


__all__ = ["KAPPA_THRESHOLD", "cohen_kappa", "reviewer_agreement"]