from __future__ import annotations

import time
from contextlib import asynccontextmanager

try:
    from prometheus_client import Counter, Gauge, Histogram, REGISTRY

    _HAS_PROMETHEUS = True
except ImportError:
    _HAS_PROMETHEUS = False


if _HAS_PROMETHEUS:
    da_run_created = Counter(
        "deepagents_runs_created_total",
        "Total Runs created in DeepAgents engine",
        ["agent_slug"],
        registry=REGISTRY,
    )
    da_run_completed = Counter(
        "deepagents_runs_completed_total",
        "Total Runs completed in DeepAgents engine",
        ["agent_slug"],
        registry=REGISTRY,
    )
    da_run_failed = Counter(
        "deepagents_runs_failed_total",
        "Total Runs failed in DeepAgents engine",
        ["agent_slug", "error_type"],
        registry=REGISTRY,
    )
    da_run_duration = Histogram(
        "deepagents_run_duration_seconds",
        "DeepAgents Run duration",
        ["agent_slug"],
        buckets=(0.5, 1, 2, 5, 10, 30, 60, 120, 300),
        registry=REGISTRY,
    )
    da_run_active = Gauge(
        "deepagents_runs_active",
        "Currently executing DeepAgents Runs",
        registry=REGISTRY,
    )
else:
    def _noop(*args, **kwargs):
        return None

    class _Noop:
        inc = staticmethod(_noop)
        dec = staticmethod(_noop)
        observe = staticmethod(_noop)
        @staticmethod
        def labels(*args, **kwargs):
            return _Noop()

    da_run_created = da_run_completed = da_run_failed = _Noop()
    da_run_duration = _Noop()
    da_run_active = _Noop()


@asynccontextmanager
async def track_deepagents_run(agent_slug: str):
    da_run_active.inc()
    start = time.monotonic()
    try:
        yield
    finally:
        elapsed = time.monotonic() - start
        da_run_duration.labels(agent_slug=agent_slug).observe(elapsed)
        da_run_active.dec()