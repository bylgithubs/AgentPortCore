"""L3 人工评审一致性适配层（从 EvalSample 抽取评审对，委托内核计算）。"""

from __future__ import annotations

from agentportcore.evaluation.agreement import KAPPA_THRESHOLD, cohen_kappa, reviewer_agreement

from eval.datasets.schema import EvalSample

__all__ = ["KAPPA_THRESHOLD", "cohen_kappa", "l3_reviewer_agreement"]


def l3_reviewer_agreement(samples: list[EvalSample]) -> dict[str, object]:
    pairs: list[tuple[bool, bool, float, float]] = []
    for s in samples:
        reviewers = (s.expected or {}).get("reviewers") or []
        if len(reviewers) < 2:
            continue
        a, b = reviewers[0], reviewers[1]
        pairs.append(
            (
                bool(a.get("passed")),
                bool(b.get("passed")),
                float(a.get("quality_score") or 0.0),
                float(b.get("quality_score") or 0.0),
            )
        )
    return reviewer_agreement(pairs)
