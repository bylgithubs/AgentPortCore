"""AgentMesh LangGraph PG Engine 自定义 Prometheus metrics。

在 Run 生命周期关键节点埋点：
  run_created     Counter   标签: agent_slug, uid
  run_completed   Counter   标签: agent_slug
  run_failed      Counter   标签: agent_slug, error_type
  run_retrying    Counter   标签: agent_slug, attempt
  run_cancelled   Counter   标签: agent_slug
  run_duration    Histogram 标签: agent_slug
  run_active      Gauge     当前执行中 Run 数
"""
from __future__ import annotations

import time
from contextlib import contextmanager

try:
    from prometheus_client import (
        Counter,
        Gauge,
        Histogram,
        REGISTRY,
    )

    _HAS_PROMETHEUS = True
except ImportError:  # pragma: no cover
    _HAS_PROMETHEUS = False


if _HAS_PROMETHEUS:
    run_created = Counter(
        "agentmesh_runs_created_total",
        "Total Runs created",
        ["agent_slug"],
        registry=REGISTRY,
    )
    run_completed = Counter(
        "agentmesh_runs_completed_total",
        "Total Runs completed successfully",
        ["agent_slug"],
        registry=REGISTRY,
    )
    run_failed = Counter(
        "agentmesh_runs_failed_total",
        "Total Runs failed",
        ["agent_slug", "error_type"],
        registry=REGISTRY,
    )
    run_retrying = Counter(
        "agentmesh_runs_retrying_total",
        "Total Run retry attempts",
        ["agent_slug"],
        registry=REGISTRY,
    )
    run_cancelled = Counter(
        "agentmesh_runs_cancelled_total",
        "Total Runs cancelled by user",
        ["agent_slug"],
        registry=REGISTRY,
    )
    run_duration = Histogram(
        "agentmesh_run_duration_seconds",
        "Run execution duration in seconds",
        ["agent_slug"],
        buckets=(0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600),
        registry=REGISTRY,
    )
    run_active = Gauge(
        "agentmesh_runs_active",
        "Currently executing Runs",
        registry=REGISTRY,
    )
else:  # pragma: no cover
    def _noop(*args, **kwargs):
        return None

    class _Noop:
        inc = staticmethod(_noop)
        dec = staticmethod(_noop)
        observe = staticmethod(_noop)
        @staticmethod
        def labels(*args, **kwargs):
            return _Noop()

    run_created = run_completed = run_failed = run_retrying = run_cancelled = _Noop()
    run_duration = _Noop()
    run_active = _Noop()


@contextmanager
def track_run_duration(agent_slug: str):
    """上下文管理器：追踪 Run 执行时长 + active gauge。

    Usage:
        with track_run_duration("chatbot"):
            await executor.execute(run_id)
    """
    run_active.inc()
    start = time.monotonic()
    try:
        yield
    finally:
        elapsed = time.monotonic() - start
        run_duration.labels(agent_slug=agent_slug).observe(elapsed)
        run_active.dec()


def emit_created(agent_slug: str) -> None:
    run_created.labels(agent_slug=agent_slug).inc()


def emit_completed(agent_slug: str) -> None:
    run_completed.labels(agent_slug=agent_slug).inc()


def emit_failed(agent_slug: str, error_type: str = "unknown") -> None:
    run_failed.labels(agent_slug=agent_slug, error_type=error_type).inc()


def emit_retrying(agent_slug: str) -> None:
    run_retrying.labels(agent_slug=agent_slug).inc()


def emit_cancelled(agent_slug: str) -> None:
    run_cancelled.labels(agent_slug=agent_slug).inc()