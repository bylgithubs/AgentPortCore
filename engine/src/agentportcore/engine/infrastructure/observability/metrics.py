from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

# 进程内保留的 run 级指标上限，对齐 OTelTracer.MAX_IN_MEMORY_TRACES；超出后按
# 插入顺序淘汰最旧记录，避免长期运行 _run_metrics 只增不减导致内存泄漏。
MAX_IN_MEMORY_RUN_METRICS = 2000

# 每个 histogram 保留的最近样本数上限；observe 高频调用（HTTP 请求 / run / 心跳 /
# checkpoint）下 list 只 append 不淘汰会无界膨胀，超出后截断保留最新 N 个，
# 对齐 LatencyTracker.window_size 的滑动窗口模式。
MAX_IN_MEMORY_HISTOGRAM_SAMPLES = 1000


@dataclass
class LatencyTracker:
    """延迟追踪器（滑动窗口 p50/p95/p99）"""

    window_size: int = 100
    _samples: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))

    def record(self, label: str, latency_ms: float) -> None:
        samples = self._samples[label]
        samples.append(latency_ms)
        if len(samples) > self.window_size:
            self._samples[label] = samples[-self.window_size :]

    def percentile(self, label: str, p: float) -> float:
        samples = self._samples.get(label, [])
        if not samples:
            return 0.0
        sorted_samples = sorted(samples)
        idx = int(len(sorted_samples) * p)
        idx = min(idx, len(sorted_samples) - 1)
        return sorted_samples[idx]

    def stats(self, label: str) -> dict[str, float]:
        samples = self._samples.get(label, [])
        if not samples:
            return {"count": 0, "avg": 0, "p50": 0, "p95": 0, "p99": 0}
        return {
            "count": len(samples),
            "avg": sum(samples) / len(samples),
            "p50": self.percentile(label, 0.5),
            "p95": self.percentile(label, 0.95),
            "p99": self.percentile(label, 0.99),
        }


@dataclass
class TokenCounter:
    """Token 使用量追踪"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    calls_count: int = 0

    def add(self, prompt: int = 0, completion: int = 0, cost: float = 0.0) -> None:
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += prompt + completion
        self.estimated_cost_usd += cost
        self.calls_count += 1

    def reset(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.estimated_cost_usd = 0.0
        self.calls_count = 0


class MetricsCollector:
    """统一指标采集器"""

    def __init__(self) -> None:
        self.token_counter: TokenCounter = TokenCounter()
        self.latency: LatencyTracker = LatencyTracker()
        self._run_metrics: dict[str, dict[str, Any]] = {}
        self._counters: dict[str, int] = {}
        self._gauges: dict[str, float] = {}
        self._histograms: dict[str, list[float]] = {}

    @staticmethod
    def _compose_key(name: str, labels: dict[str, str] | None = None) -> str:
        if not labels:
            return name
        suffix = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
        return f"{name}[{suffix}]"

    def incr(self, name: str, *, labels: dict[str, str] | None = None) -> None:
        key = self._compose_key(name, labels)
        self._counters[key] = self._counters.get(key, 0) + 1

    def set_gauge(self, name: str, value: float) -> None:
        self._gauges[name] = value

    def observe(self, name: str, value: float, *, labels: dict[str, str] | None = None) -> None:
        samples = self._histograms.setdefault(name, [])
        samples.append(value)
        if len(samples) > MAX_IN_MEMORY_HISTOGRAM_SAMPLES:
            # 截断保留最新 N 个样本，避免高频 observe 下无界内存泄漏。
            self._histograms[name] = samples[-MAX_IN_MEMORY_HISTOGRAM_SAMPLES:]

    def get_counter(self, name: str, labels: dict[str, str] | None = None) -> int:
        return self._counters.get(self._compose_key(name, labels), 0)

    def all_counters(self) -> dict[str, int]:
        return dict(self._counters)

    def snapshot(self) -> dict[str, Any]:
        hist_summaries = {}
        for name, samples in self._histograms.items():
            if not samples:
                hist_summaries[name] = {"count": 0}
                continue
            sorted_s = sorted(samples)
            n = len(sorted_s)
            hist_summaries[name] = {
                "count": n,
                "sum": sum(sorted_s),
                "avg": sum(sorted_s) / n,
                "p50": sorted_s[int(n * 0.5)],
                "p95": sorted_s[int(n * 0.95)],
                "p99": sorted_s[int(n * 0.99)],
            }
        return {
            "counters": dict(self._counters),
            "gauges": dict(self._gauges),
            "histograms": hist_summaries,
            "system": self.system_stats(),
        }

    def start_run(self, run_id: str) -> None:
        self._run_metrics[run_id] = {
            "start_time": time.time(),
            "tokens": {"prompt": 0, "completion": 0},
            "status": "running",
            "steps": 0,
        }
        self._evict_old_run_metrics()
        self._sync_active_gauges()

    def end_run(self, run_id: str, status: str) -> None:
        if run_id in self._run_metrics:
            run_metrics = self._run_metrics[run_id]
            start_time = run_metrics.get("start_time") or time.time()
            duration_ms = (time.time() - start_time) * 1000
            run_metrics["status"] = status
            run_metrics["duration_ms"] = duration_ms
            self._sync_active_gauges()

            from agentportcore.engine.infrastructure.observability.metrics_alert import (
                check_error_rate_alert,
                check_latency_alert,
            )

            check_latency_alert(f"run:{run_id}", duration_ms)

            total_runs = len(self._run_metrics)
            failed_runs = sum(1 for m in self._run_metrics.values() if m.get("status") == "failed")
            check_error_rate_alert(total_runs, failed_runs)

    def record_run_latency(self, run_id: str, latency_ms: float) -> None:
        self.latency.record(f"run:{run_id}", latency_ms)

    def record_step(self, run_id: str, token_usage: int | None = None) -> None:
        if run_id in self._run_metrics:
            self._run_metrics[run_id]["steps"] += 1
            if token_usage:
                self._run_metrics[run_id]["tokens"]["completion"] += token_usage

    def record_token_usage(self, usage: dict | None, run_id: str | None = None) -> None:
        if not usage:
            return
        prompt = int(usage.get("input_tokens") or 0)
        completion = int(usage.get("output_tokens") or 0)
        calls = int(usage.get("calls") or 0)
        if not (prompt or completion or calls):
            return
        self.token_counter.prompt_tokens += prompt
        self.token_counter.completion_tokens += completion
        self.token_counter.total_tokens += prompt + completion
        self.token_counter.calls_count += calls
        if run_id:
            run_tokens = self._run_metrics.setdefault(run_id, {}).setdefault("tokens", {})
            run_tokens["input_tokens"] = int(run_tokens.get("input_tokens", 0) or 0) + prompt
            run_tokens["output_tokens"] = int(run_tokens.get("output_tokens", 0) or 0) + completion
            self._evict_old_run_metrics()

    def run_stats(self, run_id: str) -> dict[str, Any]:
        return self._run_metrics.get(run_id, {})

    def system_stats(self) -> dict[str, Any]:
        return {
            "total_token_usage": self.token_counter.total_tokens,
            "prompt_tokens": self.token_counter.prompt_tokens,
            "completion_tokens": self.token_counter.completion_tokens,
            "total_calls": self.token_counter.calls_count,
            "estimated_cost_usd": round(self.token_counter.estimated_cost_usd, 4),
            "tracked_runs": len(self._run_metrics),
        }

    def _sync_active_gauges(self) -> None:
        active = sum(1 for m in self._run_metrics.values() if m.get("status") == "running")
        self._gauges["runs_active"] = float(active)

    def _evict_old_run_metrics(self) -> None:
        # 按插入顺序（dict 保序）淘汰最旧记录，对齐 OTelTracer._evict_old_traces。
        # 已结束 run 的指标在评测取数完成前不会被立即删除（由容量上限统一回收）。
        while len(self._run_metrics) > MAX_IN_MEMORY_RUN_METRICS:
            oldest = next(iter(self._run_metrics))
            self._run_metrics.pop(oldest, None)


metrics = MetricsCollector()