"""分数漂移检测（纯算法，零外部依赖）。

用于生产采样闭环：从 Langfuse 拉取近期分数后，与历史 baseline（均值/标准差）
对比，识别质量劣化或异常波动。所有计算离线可测，不依赖服务端。

判定口径（简单、可解释，避免过度设计）：
  * ``z_score = (current_mean - baseline_mean) / baseline_std``
  * 样本量不足 ``min_samples`` 不判定（避免小样本误报）
  * ``baseline_std == 0`` 时退化为绝对偏移判定：``|delta| >= abs_zero_threshold``
  * ``|z_score| >= threshold_z`` 视为漂移；``direction`` 标记升降方向
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class DriftResult:
    metric: str
    drifted: bool
    direction: str  # "up" | "down" | "none"
    current_mean: float
    baseline_mean: float
    delta: float
    z_score: float | None
    sample_count: int
    threshold_z: float
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "metric": self.metric,
            "drifted": self.drifted,
            "direction": self.direction,
            "current_mean": round(self.current_mean, 6),
            "baseline_mean": round(self.baseline_mean, 6),
            "delta": round(self.delta, 6),
            "z_score": round(self.z_score, 4) if self.z_score is not None else None,
            "sample_count": self.sample_count,
            "threshold_z": self.threshold_z,
            "reason": self.reason,
        }


def compute_baseline(values: list[float]) -> tuple[float, float]:
    """由历史样本计算 (mean, std)。空序列返回 (0.0, 0.0)。"""
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / n
    return mean, math.sqrt(var)


def detect_drift(
    current: list[float],
    baseline_mean: float,
    baseline_std: float,
    *,
    threshold_z: float = 2.0,
    min_samples: int = 5,
    abs_zero_threshold: float = 0.1,
    metric: str = "",
) -> DriftResult:
    """对比当前窗口与 baseline，返回漂移判定结果。"""
    n = len(current)
    if n == 0:
        return DriftResult(
            metric=metric,
            drifted=False,
            direction="none",
            current_mean=0.0,
            baseline_mean=baseline_mean,
            delta=-baseline_mean,
            z_score=None,
            sample_count=0,
            threshold_z=threshold_z,
            reason="no current samples",
        )

    current_mean = sum(current) / n
    delta = current_mean - baseline_mean

    if n < min_samples:
        return DriftResult(
            metric=metric,
            drifted=False,
            direction="none",
            current_mean=current_mean,
            baseline_mean=baseline_mean,
            delta=delta,
            z_score=None,
            sample_count=n,
            threshold_z=threshold_z,
            reason=f"insufficient samples ({n} < {min_samples})",
        )

    if baseline_std > 0:
        z_score = delta / baseline_std
        drifted = abs(z_score) >= threshold_z
        reason = f"|z|={abs(z_score):.3f} >= {threshold_z}" if drifted else f"|z|={abs(z_score):.3f} < {threshold_z}"
    else:
        z_score = None
        drifted = abs(delta) >= abs_zero_threshold
        reason = (
            f"baseline_std=0, |delta|={abs(delta):.3f} >= {abs_zero_threshold}"
            if drifted
            else f"baseline_std=0, |delta|={abs(delta):.3f} < {abs_zero_threshold}"
        )

    if not drifted:
        direction = "none"
    elif delta > 0:
        direction = "up"
    else:
        direction = "down"

    return DriftResult(
        metric=metric,
        drifted=drifted,
        direction=direction,
        current_mean=current_mean,
        baseline_mean=baseline_mean,
        delta=delta,
        z_score=z_score,
        sample_count=n,
        threshold_z=threshold_z,
        reason=reason,
    )


__all__ = ["DriftResult", "compute_baseline", "detect_drift"]