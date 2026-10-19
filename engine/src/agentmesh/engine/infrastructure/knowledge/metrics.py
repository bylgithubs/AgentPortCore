from __future__ import annotations

from typing import Any

from loguru import logger


_counters: dict[str, int] = {}
_histograms: dict[str, list[float]] = {}
_gauges: dict[str, float] = {}
_labels_registry: dict[str, list[dict[str, str]]] = {}


def incr(name: str, value: int = 1, *, labels: dict[str, str] | None = None) -> None:
    key = name
    if labels:
        key = f"{name}|{_labels_key(labels)}"
    _counters[key] = _counters.get(key, 0) + value

    if labels and name not in _labels_registry:
        _labels_registry[name] = []
    if labels and labels not in _labels_registry.get(name, []):
        _labels_registry.setdefault(name, []).append(dict(labels))


def observe(name: str, value: float, *, labels: dict[str, str] | None = None) -> None:
    key = name
    if labels:
        key = f"{name}|{_labels_key(labels)}"
    _histograms.setdefault(key, []).append(value)

    if labels and name not in _labels_registry:
        _labels_registry[name] = []
    if labels and labels not in _labels_registry.get(name, []):
        _labels_registry.setdefault(name, []).append(dict(labels))


def set_gauge(name: str, value: float, *, labels: dict[str, str] | None = None) -> None:
    key = name
    if labels:
        key = f"{name}|{_labels_key(labels)}"
    _gauges[key] = float(value)

    if labels and name not in _labels_registry:
        _labels_registry[name] = []
    if labels and labels not in _labels_registry.get(name, []):
        _labels_registry.setdefault(name, []).append(dict(labels))


def get_counter(name: str, *, labels: dict[str, str] | None = None) -> int:
    key = name
    if labels:
        key = f"{name}|{_labels_key(labels)}"
    return _counters.get(key, 0)


def get_histogram(name: str, *, labels: dict[str, str] | None = None) -> list[float]:
    key = name
    if labels:
        key = f"{name}|{_labels_key(labels)}"
    return _histograms.get(key, [])


def get_gauge(name: str, *, labels: dict[str, str] | None = None) -> float:
    key = name
    if labels:
        key = f"{name}|{_labels_key(labels)}"
    return _gauges.get(key, 0.0)


def get_all_metrics() -> dict[str, Any]:
    counters_out: dict[str, int] = {}
    for key, val in _counters.items():
        counters_out[key] = val

    histograms_out: dict[str, dict[str, float]] = {}
    for key, vals in _histograms.items():
        if not vals:
            continue
        sorted_vals = sorted(vals)
        n = len(sorted_vals)
        histograms_out[key] = {
            "count": n,
            "avg": sum(vals) / n,
            "min": sorted_vals[0],
            "max": sorted_vals[-1],
            "p50": sorted_vals[int(n * 0.5)],
            "p95": sorted_vals[int(n * 0.95)] if n > 1 else sorted_vals[0],
            "p99": sorted_vals[int(n * 0.99)] if n > 1 else sorted_vals[0],
        }

    return {"counters": counters_out, "histograms": histograms_out, "gauges": dict(_gauges)}


def reset_all() -> None:
    _counters.clear()
    _histograms.clear()
    _gauges.clear()
    _labels_registry.clear()


def _labels_key(labels: dict[str, str]) -> str:
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


_KNOWLEDGE_METRICS_COUNTERS = [
    "knowledge_search_total",
    "knowledge_search_degraded",
    "knowledge_search_timeout",
    "knowledge_reranker_fallback_total",
    "knowledge_ingest_tasks_total",
    "knowledge_circuit_breaker_open_total",
    "knowledge_reindex_tasks_total",
    "knowledge_cache_hit_total",
    "knowledge_cache_miss_total",
]

_KNOWLEDGE_METRICS_HISTOGRAMS = [
    "knowledge_search_latency_ms",
    "knowledge_search_result_count",
    "knowledge_ingest_latency_ms",
    "knowledge_cache_latency_ms",
]

_KNOWLEDGE_METRICS_GAUGES = [
    "knowledge_circuit_state",
    "knowledge_cache_hit_ratio",
    "knowledge_reindex_progress_percent",
]


def get_knowledge_metrics_registry() -> dict[str, Any]:
    return {
        "counters": _KNOWLEDGE_METRICS_COUNTERS,
        "histograms": _KNOWLEDGE_METRICS_HISTOGRAMS,
        "gauges": _KNOWLEDGE_METRICS_GAUGES,
    }