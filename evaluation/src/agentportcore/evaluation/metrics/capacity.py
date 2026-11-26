"""locust 容量压测结果的纯函数判定内核。

与 :mod:`agentportcore.evaluation.metrics.regression` 同构：
- 纯数据结构 + 纯判断函数，离线可单测，不导入 locust；
- 不调用 LLM，结果可序列化；
- 默认仅输出参考结论、不阻塞门禁（``block_on_breach=False``），
  显式传 ``True`` 时存在真实 breach 才置 ``blocking``，不可达/样本不足
  的 skip 永不阻塞，避免噪声阻断 CI。

消费 locust ``--csv`` 导出的 ``*_stats.csv`` 中 ``Type=Aggregated`` 行，
字段映射见 :func:`parse_locust_stats_row`。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class CapacityStats:
    """locust 聚合统计（毫秒 / 次）。"""

    requests: int = 0
    failures: int = 0
    avg_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    rps: float = 0.0

    def failure_rate(self) -> float:
        return (self.failures / self.requests) if self.requests > 0 else 0.0


@dataclass(frozen=True)
class CapacityThresholds:
    """容量门禁阈值（默认值为宽松的冒烟基线，可按需收紧）。"""

    p95_max_ms: float = 1000.0
    failure_rate_max: float = 0.01
    min_requests: int = 1


@dataclass
class CapacityResult:
    """容量门禁判定结论。"""

    passed: bool
    skipped: bool
    blocking: bool
    breaches: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    thresholds: dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_locust_stats_row(row: dict[str, Any]) -> CapacityStats:
    """将 locust ``*_stats.csv`` 的 Aggregated 行（DictReader 字典）映射为 :class:`CapacityStats`。

    locust 2.x ``_stats.csv`` 列名：``Request Count`` / ``Failure Count`` /
    ``Average Response Time`` / ``50%`` / ``95%`` / ``99%`` / ``Requests/s``。
    缺失或空字段按 0 / None 处理。
    """

    def _to_int(key: str) -> int:
        raw = row.get(key)
        try:
            return int(float(raw)) if raw not in (None, "") else 0
        except (TypeError, ValueError):
            return 0

    def _to_float(key: str) -> float | None:
        raw = row.get(key)
        try:
            return float(raw) if raw not in (None, "") else None
        except (TypeError, ValueError):
            return None

    rps = _to_float("Requests/s")
    return CapacityStats(
        requests=_to_int("Request Count"),
        failures=_to_int("Failure Count"),
        avg_ms=_to_float("Average Response Time"),
        p50_ms=_to_float("50%"),
        p95_ms=_to_float("95%"),
        p99_ms=_to_float("99%"),
        rps=rps if rps is not None else 0.0,
    )


def evaluate_capacity(
    stats: CapacityStats | dict[str, Any],
    thresholds: CapacityThresholds | dict[str, Any] | None = None,
    *,
    block_on_breach: bool = False,
) -> CapacityResult:
    """判定一次容量压测是否通过。

    - ``requests < min_requests`` → ``skipped``（无法判定，永不阻塞）；
    - ``p95 > p95_max_ms`` 或 ``failure_rate > failure_rate_max`` → breach；
    - ``passed = not skipped and not breaches``；
    - ``blocking = block_on_breach and passed is False and not skipped``。
    """
    if isinstance(stats, CapacityStats):
        st = stats
    elif isinstance(stats, dict) and "requests" in stats:
        st = CapacityStats(**{k: stats[k] for k in stats})
    else:
        st = parse_locust_stats_row(stats)

    th = thresholds if isinstance(thresholds, CapacityThresholds) else CapacityThresholds(**(thresholds or {}))

    breaches: list[str] = []
    if st.requests < th.min_requests:
        return CapacityResult(
            passed=False,
            skipped=True,
            blocking=False,
            stats={
                "requests": st.requests,
                "failures": st.failures,
                "p95_ms": st.p95_ms,
                "rps": st.rps,
            },
            thresholds={
                "p95_max_ms": th.p95_max_ms,
                "failure_rate_max": th.failure_rate_max,
                "min_requests": th.min_requests,
            },
            reason=f"insufficient requests: {st.requests} < min_requests {th.min_requests}",
        )

    fr = st.failure_rate()
    if st.p95_ms is not None and st.p95_ms > th.p95_max_ms:
        breaches.append(f"p95 {st.p95_ms:.1f}ms > {th.p95_max_ms:.1f}ms")
    if fr > th.failure_rate_max:
        breaches.append(f"failure_rate {fr:.4f} > {th.failure_rate_max:.4f}")

    passed = not breaches
    return CapacityResult(
        passed=passed,
        skipped=False,
        blocking=block_on_breach and not passed,
        breaches=breaches,
        stats={
            "requests": st.requests,
            "failures": st.failures,
            "failure_rate": round(fr, 6),
            "avg_ms": st.avg_ms,
            "p50_ms": st.p50_ms,
            "p95_ms": st.p95_ms,
            "p99_ms": st.p99_ms,
            "rps": round(st.rps, 3),
        },
        thresholds={
            "p95_max_ms": th.p95_max_ms,
            "failure_rate_max": th.failure_rate_max,
            "min_requests": th.min_requests,
        },
        reason="" if passed else "; ".join(breaches),
    )
