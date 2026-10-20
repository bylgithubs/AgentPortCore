"""Prometheus metrics helpers — contracts 层横切关注点。

EngineOrchestrator / Domain Service 在 Layer 2/3 层 import 此模块注册 Counter/Gauge/Histogram。
使用 prometheus_client 的全局默认 Registry，Adapter 层 FastAPI /metrics 端点自动 export。
"""

from __future__ import annotations

from typing import Any

from prometheus_client import Counter, Gauge, Histogram


COUNTERS: dict[str, Counter] = {}
GAUGES: dict[str, Gauge] = {}
HISTOGRAMS: dict[str, Histogram] = {}


def ensure_metrics() -> dict[str, Any]:
    """注册 EngineOrchestrator 全部业务指标到 Prometheus 默认 Registry。"""
    if COUNTERS:
        return {"counters": COUNTERS, "gauges": GAUGES, "histograms": HISTOGRAMS}

    COUNTERS["runs_total"] = Counter(
        "ahex_runs_total",
        "Total EngineOrchestrator run() invocations",
        ["subject", "status"],
    )
    COUNTERS["aaif_checks_total"] = Counter(
        "ahex_aaif_checks_total",
        "AAIF governance checks total",
        ["checkpoint", "result", "severity"],
    )
    COUNTERS["circuit_breaker_state"] = Counter(
        "ahex_circuit_breaker_state",
        "CircuitBreaker state transitions",
        ["level", "state"],
    )
    COUNTERS["circuit_breaker_failures_total"] = Counter(
        "ahex_circuit_breaker_failures_total",
        "CircuitBreaker consecutive failure counts",
        ["level"],
    )
    COUNTERS["quota_tokens_consumed_total"] = Counter(
        "ahex_quota_tokens_consumed_total",
        "Tokens consumed per run",
        ["subject"],
    )
    COUNTERS["quota_calls_total"] = Counter(
        "ahex_quota_calls_total",
        "API calls counted against quota",
        ["subject"],
    )
    GAUGES["quota_concurrency_active"] = Gauge(
        "ahex_quota_concurrency_active",
        "Currently active concurrent runs per subject",
        ["subject"],
    )
    HISTOGRAMS["federation_router_duration"] = Histogram(
        "ahex_federation_router_duration_seconds",
        "FederationRouter route_task latency",
        ["level"],
    )
    HISTOGRAMS["run_duration"] = Histogram(
        "ahex_run_duration_seconds",
        "Total EngineOrchestrator run() duration",
        ["status"],
    )
    return {"counters": COUNTERS, "gauges": GAUGES, "histograms": HISTOGRAMS}
