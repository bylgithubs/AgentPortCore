from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.infrastructure.observability.alert_service import (
    AlertCategory,
    AlertSeverity,
    fire_and_forget_alert,
)
from agentportcore.engine.infrastructure.observability.metrics_alert import check_slo_breach_alert
from loguru import logger


@dataclass
class SloDefinition:
    name: str
    description: str
    target: float
    unit: str
    lower_is_better: bool = False


SLO_DEFINITIONS: dict[str, SloDefinition] = {
    "l1_success_rate": SloDefinition("l1_success_rate", "L1任务成功率", 0.99, "%"),
    "l2_success_rate": SloDefinition("l2_success_rate", "L2任务成功率", 0.95, "%"),
    "l3_success_rate": SloDefinition("l3_success_rate", "L3任务成功率", 0.90, "%"),
    "l1_p95_latency": SloDefinition("l1_p95_latency", "L1响应时延P95", 10.0, "s", lower_is_better=True),
    "l2_p95_latency": SloDefinition("l2_p95_latency", "L2响应时延P95", 60.0, "s", lower_is_better=True),
    "l3_p95_latency": SloDefinition("l3_p95_latency", "L3响应时延P95", 180.0, "s", lower_is_better=True),
    "replan_convergence_rate": SloDefinition("replan_convergence_rate", "重规划收敛率", 0.85, "%"),
    "oscillation_rate": SloDefinition("oscillation_rate", "震荡率", 0.03, "%", lower_is_better=True),
    "config_hot_apply_latency": SloDefinition("config_hot_apply_latency", "配置热生效时延", 3.0, "s", lower_is_better=True),
}


@dataclass
class _SloSample:
    timestamp: float
    value: float
    level: str = ""


class SloTracker:
    """SLO 合规性追踪器 — 实施方案 10.7 SLO定义.

    职责:
      - 按滑动窗口采集各 SLO 指标样本
      - 计算窗口内合规率
      - SLO 不达标触发告警
      - 连续 N 次不达标触发配置自动回滚
    """

    DEFAULT_WINDOW_SECONDS = 300
    DEFAULT_CONSECUTIVE_BREACHES_FOR_ROLLBACK = 3
    DEFAULT_EVALUATION_INTERVAL_SECONDS = 60
    DEFAULT_BREACH_HISTORY_LIMIT = 2000

    def __init__(
        self,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
        consecutive_breaches_for_rollback: int = DEFAULT_CONSECUTIVE_BREACHES_FOR_ROLLBACK,
    ) -> None:
        self._window = window_seconds
        self._rollback_threshold = consecutive_breaches_for_rollback
        self._samples: dict[str, deque[_SloSample]] = {name: deque() for name in SLO_DEFINITIONS}
        self._consecutive_breaches: dict[str, int] = {name: 0 for name in SLO_DEFINITIONS}
        self._breach_history: dict[str, deque[dict[str, Any]]] = {
            name: deque(maxlen=self.DEFAULT_BREACH_HISTORY_LIMIT) for name in SLO_DEFINITIONS
        }
        self._last_rollback_at: dict[str, float] = {}

    def record_success(self, level: str, success: bool) -> None:
        name = f"{level}_success_rate"
        if name not in SLO_DEFINITIONS:
            return
        self._samples[name].append(_SloSample(timestamp=time.time(), value=1.0 if success else 0.0, level=level))

    def record_latency(self, level: str, latency_seconds: float) -> None:
        name = f"{level}_p95_latency"
        if name not in SLO_DEFINITIONS:
            return
        self._samples[name].append(_SloSample(timestamp=time.time(), value=latency_seconds, level=level))

    def record_replan_outcome(self, success: bool) -> None:
        self._samples["replan_convergence_rate"].append(
            _SloSample(timestamp=time.time(), value=1.0 if success else 0.0)
        )

    def record_oscillation(self, replan_count: int) -> None:
        is_oscillation = 1.0 if replan_count >= 3 else 0.0
        self._samples["oscillation_rate"].append(
            _SloSample(timestamp=time.time(), value=is_oscillation)
        )

    def record_config_hot_apply(self, latency_seconds: float) -> None:
        self._samples["config_hot_apply_latency"].append(
            _SloSample(timestamp=time.time(), value=latency_seconds)
        )

    def _prune_old_samples(self, name: str) -> None:
        cutoff = time.time() - self._window
        samples = self._samples[name]
        while samples and samples[0].timestamp < cutoff:
            samples.popleft()

    def evaluate(self, name: str) -> dict[str, Any]:
        if name not in SLO_DEFINITIONS:
            return {"name": name, "status": "unknown", "compliant": False}
        self._prune_old_samples(name)
        samples = self._samples[name]
        if not samples:
            return {"name": name, "status": "insufficient_data", "compliant": True, "sample_count": 0}

        values = [s.value for s in samples]
        slo = SLO_DEFINITIONS[name]
        if slo.lower_is_better:
            if name.endswith("p95_latency"):
                sorted_vals = sorted(values)
                idx = int(len(sorted_vals) * 0.95)
                measured = sorted_vals[min(idx, len(sorted_vals) - 1)]
            else:
                measured = sum(values) / len(values)
            compliant = measured <= slo.target
        else:
            measured = sum(values) / len(values)
            compliant = measured >= slo.target

        result = {
            "name": name,
            "description": slo.description,
            "target": slo.target,
            "unit": slo.unit,
            "lower_is_better": slo.lower_is_better,
            "measured": round(measured, 4),
            "sample_count": len(values),
            "compliant": compliant,
        }
        return result

    def evaluate_all(self) -> dict[str, dict[str, Any]]:
        return {name: self.evaluate(name) for name in SLO_DEFINITIONS}

    def check_and_alert(self) -> list[dict[str, Any]]:
        results = self.evaluate_all()
        breaches = []
        for name, result in results.items():
            if result.get("status") == "insufficient_data":
                continue
            if not result["compliant"]:
                self._consecutive_breaches[name] += 1
                breach_info = {
                    "name": name,
                    "measured": result["measured"],
                    "target": result["target"],
                    "consecutive_breaches": self._consecutive_breaches[name],
                    "timestamp": time.time(),
                }
                self._breach_history[name].append(breach_info)
                breaches.append(breach_info)
                slo = SLO_DEFINITIONS[name]
                check_slo_breach_alert(
                    slo_name=name,
                    value=result["measured"],
                    threshold=slo.target,
                )
                if self._consecutive_breaches[name] >= self._rollback_threshold:
                    self._trigger_rollback(name, result)
            else:
                self._consecutive_breaches[name] = 0
        return breaches

    def _trigger_rollback(self, name: str, result: dict[str, Any]) -> None:
        now = time.time()
        last = self._last_rollback_at.get(name, 0)
        cooldown = 600
        if now - last < cooldown:
            return
        self._last_rollback_at[name] = now
        logger.warning(
            f"[SloTracker] {name} breached {self._rollback_threshold}x consecutive, "
            f"triggering auto-rollback (measured={result['measured']}, target={result['target']})"
        )
        fire_and_forget_alert(
            title=f"SLO auto-rollback: {name}",
            message=f"{name} breached {self._rollback_threshold}x consecutive, measured={result['measured']}, target={result['target']}",
            category=AlertCategory.SLO_BREACH,
            severity=AlertSeverity.CRITICAL,
            extra={"slo": name, "measured": result["measured"], "target": result["target"]},
        )
        try:
            import asyncio

            from agentportcore.engine.config_loader.config_rollback import auto_rollback_on_slo_breach
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(auto_rollback_on_slo_breach("runtime", name, consecutive_breaches=self._rollback_threshold))
            except RuntimeError:
                asyncio.run(auto_rollback_on_slo_breach("runtime", name, consecutive_breaches=self._rollback_threshold))
        except Exception as exc:
            logger.error(f"[SloTracker] auto-rollback failed for {name}: {exc}")

    def get_breach_history(self, name: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if name:
            return list(reversed(self._breach_history.get(name, deque())))[:limit]
        all_breaches = []
        for n in self._breach_history:
            all_breaches.extend(self._breach_history[n])
        all_breaches.sort(key=lambda x: x["timestamp"], reverse=True)
        return all_breaches[:limit]

    def get_consecutive_breaches(self) -> dict[str, int]:
        return dict(self._consecutive_breaches)

    def prometheus_snapshot(self) -> str:
        lines: list[str] = []
        results = self.evaluate_all()
        for name, result in results.items():
            safe = name.replace(".", "_")
            measured = result.get("measured", 0)
            target = result.get("target", 0)
            compliant = 1 if result.get("compliant") else 0
            lines.append(f"# TYPE agentportcore_slo_{safe}_measured gauge")
            lines.append(f"agentportcore_slo_{safe}_measured {measured}")
            lines.append(f"# TYPE agentportcore_slo_{safe}_target gauge")
            lines.append(f"agentportcore_slo_{safe}_target {target}")
            lines.append(f"# TYPE agentportcore_slo_{safe}_compliant gauge")
            lines.append(f"agentportcore_slo_{safe}_compliant {compliant}")
        consecutive = self.get_consecutive_breaches()
        for name, count in consecutive.items():
            safe = name.replace(".", "_")
            lines.append(f"# TYPE agentportcore_slo_{safe}_consecutive_breaches gauge")
            lines.append(f"agentportcore_slo_{safe}_consecutive_breaches {count}")
        return "\n".join(lines) + "\n"


_slo_tracker_instance: SloTracker | None = None


def get_slo_tracker() -> SloTracker:
    global _slo_tracker_instance
    if _slo_tracker_instance is None:
        _slo_tracker_instance = SloTracker()
    return _slo_tracker_instance