from __future__ import annotations

from typing import Any

from loguru import logger


class MetricsPrometheusAdapter:
    """MetricsCollector → Prometheus / OTel 导出适配器

    将 AgentPortCore 内部 MetricsCollector 的 Counter/Gauge/Histogram
    转换为 Prometheus exposition 格式或 OTel Metric SDK 格式。
    """

    _PROMETHEUS_TYPE_MAP = {
        "counter": "counter",
        "gauge": "gauge",
        "histogram": "histogram",
    }

    def __init__(self) -> None:
        self._enabled = False
        self._prometheus_imported = False
        self._otel_imported = False
        self._otlp_endpoint: str | None = None

    def enable_prometheus(self) -> bool:
        try:
            import prometheus_client

            self._prometheus_imported = True
            self._enabled = True
            logger.info("Prometheus metrics export enabled")
            return True
        except ImportError:
            logger.warning("prometheus_client not installed, prometheus export disabled")
            return False

    def enable_otel_metrics(self, endpoint: str = "http://localhost:4317") -> bool:
        try:
            from opentelemetry import metrics

            self._otel_imported = True
            self._otlp_endpoint = endpoint
            self._enabled = True
            logger.info(f"OTel metrics export enabled: endpoint={endpoint}")
            return True
        except ImportError:
            logger.warning("opentelemetry metrics SDK not installed")
            return False

    def render_prometheus(self, snapshot: dict[str, Any]) -> str:
        lines: list[str] = []
        counters = snapshot.get("counters", {})
        for key, value in sorted(counters.items()):
            safe_key = self._sanitize(key)
            lines.append(f"# TYPE {safe_key} counter")
            lines.append(f"{safe_key} {value}")

        gauges = snapshot.get("gauges", {})
        for key, value in sorted(gauges.items()):
            safe_key = self._sanitize(key)
            lines.append(f"# TYPE {safe_key} gauge")
            lines.append(f"{safe_key} {value}")

        histograms = snapshot.get("histograms", {})
        for key, summary in sorted(histograms.items()):
            safe_key = self._sanitize(key)
            count = summary.get("count", 0)
            avg = summary.get("avg", 0)
            p50 = summary.get("p50", 0)
            p95 = summary.get("p95", 0)
            p99 = summary.get("p99", 0)
            lines.append(f"# TYPE {safe_key} histogram")
            lines.append(f"{safe_key}_count {count}")
            lines.append(f"{safe_key}_avg {avg:.6f}")
            lines.append(f"{safe_key}_p50 {p50:.6f}")
            lines.append(f"{safe_key}_p95 {p95:.6f}")
            lines.append(f"{safe_key}_p99 {p99:.6f}")

        system = snapshot.get("system", {})
        if system:
            for key, value in sorted(system.items()):
                if isinstance(value, (int, float)):
                    safe_key = f"agentportcore_system_{key}"
                    lines.append(f"# TYPE {safe_key} gauge")
                    lines.append(f"{safe_key} {value}")

        return "\n".join(lines) + "\n"

    @staticmethod
    def _sanitize(key: str) -> str:
        result = "agentportcore_" + key.replace("[", "_").replace("]", "").replace(",", "_").replace("=", "_")
        return "".join(c if c.isalnum() or c == "_" else "_" for c in result)

    def render_json(self, snapshot: dict[str, Any]) -> str:
        import json

        return json.dumps(snapshot, indent=2, default=str)


metrics_adapter = MetricsPrometheusAdapter()
