from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from agentportcore.engine.infrastructure.observability.metrics import MetricsCollector, metrics
from loguru import logger

_METRIC_PREFIX = "agentportcore_"

_DEFAULT_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2.5,
    5,
    10,
    30,
    60,
    120,
    300,
    600,
    math.inf,
)

_TOKEN_USAGE_MAP = {
    "total_token_usage": "agentportcore_token_usage_total_tokens",
    "prompt_tokens": "agentportcore_token_usage_prompt_tokens",
    "completion_tokens": "agentportcore_token_usage_completion_tokens",
}


class MetricsPrometheusAdapter:
    """MetricsCollector -> Prometheus exposition 格式适配器。

    输出遵循 Prometheus 文本 exposition 规范：
    - counter 统一以 ``_total`` 结尾；
    - 标签作为 ``{k="v"}`` 保留（不再拍平进指标名），支持 ``sum by (label)``；
    - histogram 输出 ``_bucket{le="..."}`` / ``_sum`` / ``_count``，兼容 ``histogram_quantile``。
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

    # ------------------------------------------------------------------
    # 渲染入口
    # ------------------------------------------------------------------
    def render_prometheus(
        self,
        snapshot: dict[str, Any],
        *,
        collector: MetricsCollector | None = None,
    ) -> str:
        lines: list[str] = []
        self._render_counters(snapshot.get("counters", {}), lines)
        self._render_gauges(snapshot.get("gauges", {}), lines)
        self._render_histograms(snapshot.get("histograms", {}), lines, collector)
        self._render_system(snapshot.get("system", {}), lines)
        return "\n".join(lines) + "\n"

    def render_json(self, snapshot: dict[str, Any]) -> str:
        import json

        return json.dumps(snapshot, indent=2, default=str)

    # ------------------------------------------------------------------
    # counters
    # ------------------------------------------------------------------
    def _render_counters(self, counters: dict[str, int | float], lines: list[str]) -> None:
        grouped: dict[str, list[tuple[dict[str, str], float]]] = {}
        for key, value in counters.items():
            base, labels = self._parse_key(key)
            metric = self._normalize_counter_name(base)
            grouped.setdefault(metric, []).append((labels, float(value)))

        for metric in sorted(grouped):
            lines.append(f"# TYPE {metric} counter")
            for labels, value in sorted(grouped[metric], key=lambda kv: sorted(kv[0].items())):
                lines.append(f"{metric}{self._format_labels(labels)} {self._fmt_value(value)}")

    # ------------------------------------------------------------------
    # gauges
    # ------------------------------------------------------------------
    def _render_gauges(self, gauges: dict[str, int | float], lines: list[str]) -> None:
        grouped: dict[str, list[tuple[dict[str, str], float]]] = {}
        for key, value in gauges.items():
            base, labels = self._parse_key(key)
            metric = self._normalize_gauge_name(base)
            grouped.setdefault(metric, []).append((labels, float(value)))

        for metric in sorted(grouped):
            lines.append(f"# TYPE {metric} gauge")
            for labels, value in sorted(grouped[metric], key=lambda kv: sorted(kv[0].items())):
                lines.append(f"{metric}{self._format_labels(labels)} {self._fmt_value(value)}")

    # ------------------------------------------------------------------
    # histograms
    # ------------------------------------------------------------------
    def _render_histograms(
        self,
        histograms: dict[str, dict[str, Any]],
        lines: list[str],
        collector: MetricsCollector | None,
    ) -> None:
        raw_samples = getattr(collector, "_histograms", None) if collector is not None else None
        for name in sorted(histograms):
            metric = self._normalize_histogram_name(self._parse_key(name)[0])
            summary = histograms[name] or {}

            samples: list[float] = []
            if raw_samples is not None:
                samples = list(raw_samples.get(name, []))

            lines.append(f"# TYPE {metric} histogram")
            if samples:
                bucket_counts = self._bucket_counts(samples)
                total = float(len(samples))
                total_sum = float(summary.get("sum", sum(samples)))
                for boundary, count in zip(_DEFAULT_BUCKETS, bucket_counts):
                    le = "+Inf" if math.isinf(boundary) else self._fmt_value(boundary)
                    lines.append(f'{metric}_bucket{{le="{le}"}} {count}')
                lines.append(f"{metric}_sum {self._fmt_value(total_sum)}")
                lines.append(f"{metric}_count {int(total)}")
            else:
                count = int(summary.get("count", 0))
                total_sum = float(summary.get("sum", summary.get("avg", 0) * count))
                lines.append(f'{metric}_bucket{{le="+Inf"}} {count}')
                lines.append(f"{metric}_sum {self._fmt_value(total_sum)}")
                lines.append(f"{metric}_count {count}")

    # ------------------------------------------------------------------
    # system / token usage
    # ------------------------------------------------------------------
    def _render_system(self, system: dict[str, Any], lines: list[str]) -> None:
        if not system:
            return

        token_lines: list[str] = []
        for sys_key, metric in _TOKEN_USAGE_MAP.items():
            if sys_key in system and isinstance(system[sys_key], (int, float)):
                token_lines.append((metric, float(system[sys_key])))
        if token_lines:
            for metric, value in sorted(token_lines):
                lines.append(f"# TYPE {metric} counter")
                lines.append(f"{metric} {self._fmt_value(value)}")

        for key, value in sorted(system.items()):
            if key in _TOKEN_USAGE_MAP:
                continue
            if isinstance(value, (int, float)):
                metric = f"{_METRIC_PREFIX}system_{self._sanitize_name(key)}"
                lines.append(f"# TYPE {metric} gauge")
                lines.append(f"{metric} {self._fmt_value(value)}")

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_key(key: str) -> tuple[str, dict[str, str]]:
        if "[" not in key:
            return key, {}
        base, rest = key.split("[", 1)
        rest = rest.rstrip("]")
        labels: dict[str, str] = {}
        for pair in rest.split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                labels[k.strip()] = v.strip()
        return base, labels

    @staticmethod
    def _sanitize_name(name: str) -> str:
        return "".join(c if c.isalnum() or c == "_" else "_" for c in name)

    @classmethod
    def _normalize_counter_name(cls, base: str) -> str:
        name = cls._strip_prefix(cls._sanitize_name(base))
        if not name.endswith("_total"):
            name = f"{name}_total"
        return f"{_METRIC_PREFIX}{name}"

    @classmethod
    def _normalize_gauge_name(cls, base: str) -> str:
        name = cls._strip_prefix(cls._sanitize_name(base))
        if name.endswith("_total"):
            name = name[: -len("_total")]
        return f"{_METRIC_PREFIX}{name}"

    @classmethod
    def _normalize_histogram_name(cls, base: str) -> str:
        name = cls._strip_prefix(cls._sanitize_name(base))
        for suffix in ("_bucket", "_sum", "_count", "_total"):
            if name.endswith(suffix):
                name = name[: -len(suffix)]
        return f"{_METRIC_PREFIX}{name}"

    @staticmethod
    def _strip_prefix(name: str) -> str:
        return name[len(_METRIC_PREFIX) :] if name.startswith(_METRIC_PREFIX) else name

    @staticmethod
    def _format_labels(labels: dict[str, str]) -> str:
        if not labels:
            return ""
        parts = [f'{k}="{MetricsPrometheusAdapter._escape_label_value(v)}"' for k, v in sorted(labels.items())]
        return "{" + ",".join(parts) + "}"

    @staticmethod
    def _escape_label_value(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    @staticmethod
    def _bucket_counts(samples: Iterable[float]) -> list[int]:
        counts = [0] * len(_DEFAULT_BUCKETS)
        for sample in samples:
            for idx, boundary in enumerate(_DEFAULT_BUCKETS):
                if sample <= boundary:
                    counts[idx] += 1
        return counts

    @staticmethod
    def _fmt_value(value: float) -> str:
        if isinstance(value, bool):
            return "1" if value else "0"
        if float(value).is_integer():
            return str(int(value))
        return str(value)

    @staticmethod
    def _sanitize(key: str) -> str:
        result = _METRIC_PREFIX + key.replace("[", "_").replace("]", "").replace(",", "_").replace("=", "_")
        return "".join(c if c.isalnum() or c == "_" else "_" for c in result)


metrics_adapter = MetricsPrometheusAdapter()


def render_all(collector: MetricsCollector = metrics) -> str:
    """统一渲染 Prometheus 文本：内部指标快照 + SLO 指标 + 官方运行时指标。

    供 API / Worker 复用。应用指标统一由 MetricsCollector 采集并渲染（``agentportcore_*``）；
    prometheus_client 默认 Registry 仅导出官方 ``python_*`` 运行时指标，不再承载应用指标。
    """
    text = metrics_adapter.render_prometheus(collector.snapshot(), collector=collector)
    try:
        from agentportcore.engine.infrastructure.observability.slo_tracker import get_slo_tracker

        text += get_slo_tracker().prometheus_snapshot()
    except Exception:
        pass
    try:
        from prometheus_client import generate_latest

        text += generate_latest().decode("utf-8")
    except Exception:
        pass
    return text