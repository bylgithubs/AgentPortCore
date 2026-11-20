"""标注者间一致性（Cohen's kappa）计算。

用于 L3 人工评审集的双人交叉评审一致性度量（实施方案终态验收项 10：
标注者间一致性 κ ≥ 0.7）。L3 Golden 样本的 ``expected.reviewers`` 携带
两位标注者的独立评分，本模块据此计算 passed 二元标签与质量分桶的 κ。
"""

from __future__ import annotations

from collections.abc import Sequence

from eval.datasets.schema import EvalSample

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


def l3_reviewer_agreement(samples: list[EvalSample]) -> dict[str, object]:
    pairs: list[tuple[str, bool, bool, float, float]] = []
    for s in samples:
        reviewers = (s.expected or {}).get("reviewers") or []
        if len(reviewers) < 2:
            continue
        a, b = reviewers[0], reviewers[1]
        pairs.append(
            (
                s.sample_id,
                bool(a.get("passed")),
                bool(b.get("passed")),
                float(a.get("quality_score") or 0.0),
                float(b.get("quality_score") or 0.0),
            )
        )
    if not pairs:
        return {"available": False, "reason": "no reviewer pairs in golden samples"}
    kappa_passed = cohen_kappa([p[1] for p in pairs], [p[2] for p in pairs])
    kappa_quality = cohen_kappa([_quality_bucket(p[3]) for p in pairs], [_quality_bucket(p[4]) for p in pairs])
    passed_ok = (kappa_passed or 0.0) >= KAPPA_THRESHOLD
    return {
        "available": True,
        "sample_count": len(pairs),
        "kappa_passed": kappa_passed,
        "kappa_quality_bucket": kappa_quality,
        "min_required": KAPPA_THRESHOLD,
        "pass_kappa_passed": passed_ok,
    }


__all__ = ["KAPPA_THRESHOLD", "cohen_kappa", "l3_reviewer_agreement"]
