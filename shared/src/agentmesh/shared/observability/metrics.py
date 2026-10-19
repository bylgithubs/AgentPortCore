from __future__ import annotations

from agentmesh.shared.config.settings import get_settings

_registry = None
_counters: dict[str, object] = {}


def get_metrics_registry():
    global _registry
    if _registry is None:
        s = get_settings()
        if s.METRICS_ENABLED:
            try:
                from prometheus_client import REGISTRY

                _registry = REGISTRY
            except ImportError:
                _registry = None
        else:
            _registry = None
    return _registry


def incr_metric(name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
    if not get_settings().METRICS_ENABLED:
        return
    try:
        from prometheus_client import Counter

        key = f"{name}|{sorted(labels.keys()) if labels else ''}"
        if key not in _counters:
            label_names = list(labels.keys()) if labels else []
            _counters[key] = Counter(name, name, label_names)
        counter = _counters[key]
        if labels:
            counter.labels(**labels).inc(value)
        else:
            counter.inc(value)
    except ImportError:
        pass
