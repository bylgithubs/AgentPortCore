"""Failure Prediction — 失败预测与预防性动作 (实施方案 resilience.failure_prediction).

信号源:
  - tool_health_history: 工具最近 N 次调用成功率/延迟
  - agent_latency_trend: Agent 响应延迟趋势 (P95)
  - data_quality_score: 上游数据质量评分
  - dependency_status: 外部依赖健康状态

预测窗口 prediction_window_seconds 内, 风险分 >= high_risk_threshold 时触发预防性动作.
"""
from __future__ import annotations

import time
from typing import Any

from loguru import logger


class FailurePredictor:
    """基于多信号源的失败风险预测器."""

    DEFAULT_CONFIG: dict[str, Any] = {
        "enabled": True,
        "signal_sources": [
            "tool_health_history",
            "agent_latency_trend",
            "data_quality_score",
            "dependency_status",
        ],
        "prediction_window_seconds": 30,
        "high_risk_threshold": 0.7,
        "preemptive_actions": {
            "tool_failure_risk": "pre_switch_alternate_tool",
            "agent_overload_risk": "pre_reassign_to_least_loaded",
            "data_quality_risk": "pre_validate_upstream",
            "dependency_degraded": "pre_use_cached_or_degrade",
        },
        "prediction_accuracy_min": 0.85,
    }

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = config or {}
        self._tool_stats: dict[str, dict[str, Any]] = {}
        self._agent_stats: dict[str, dict[str, Any]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self._config.get("enabled", True))

    def record_tool_call(
        self,
        tool_name: str,
        success: bool,
        latency_ms: float,
    ) -> None:
        """记录工具调用统计 (用于 tool_health_history 信号)."""
        now = time.time()
        stats = self._tool_stats.setdefault(
            tool_name,
            {"calls": [], "window_seconds": 300},
        )
        stats["calls"].append({"ts": now, "success": success, "latency_ms": latency_ms})
        cutoff = now - stats["window_seconds"]
        stats["calls"] = [c for c in stats["calls"] if c["ts"] >= cutoff]

    def record_agent_latency(self, agent_slug: str, latency_ms: float) -> None:
        """记录 Agent 延迟 (用于 agent_latency_trend 信号)."""
        now = time.time()
        stats = self._agent_stats.setdefault(
            agent_slug,
            {"latencies": [], "window_seconds": 300},
        )
        stats["latencies"].append({"ts": now, "latency_ms": latency_ms})
        cutoff = now - stats["window_seconds"]
        stats["latencies"] = [c for c in stats["latencies"] if c["ts"] >= cutoff]

    def predict_tool_risk(self, tool_name: str) -> float:
        """预测工具失败风险 (0.0-1.0)."""
        stats = self._tool_stats.get(tool_name)
        if not stats or not stats["calls"]:
            return 0.0
        calls = stats["calls"]
        recent = calls[-20:] if len(calls) > 20 else calls
        failure_rate = sum(1 for c in recent if not c["success"]) / len(recent)
        avg_latency = sum(c["latency_ms"] for c in recent) / len(recent)
        latency_risk = min(avg_latency / 10000.0, 1.0)
        return min(failure_rate * 0.7 + latency_risk * 0.3, 1.0)

    def predict_agent_overload(self, agent_slug: str) -> float:
        """预测 Agent 过载风险 (0.0-1.0)."""
        stats = self._agent_stats.get(agent_slug)
        if not stats or not stats["latencies"]:
            return 0.0
        latencies = [c["latency_ms"] for c in stats["latencies"]]
        latencies.sort()
        p95 = latencies[int(len(latencies) * 0.95)] if latencies else 0
        return min(p95 / 30000.0, 1.0)

    def assess_risk(
        self,
        *,
        tool_name: str | None = None,
        agent_slug: str | None = None,
        data_quality_score: float = 1.0,
        dependency_status: str = "healthy",
    ) -> dict[str, Any]:
        """综合评估失败风险.

        Returns:
            {
                "risk_score": float,
                "high_risk": bool,
                "signals": {...},
                "preemptive_action": str | None,
            }
        """
        if not self.enabled:
            return {"risk_score": 0.0, "high_risk": False, "signals": {}, "preemptive_action": None}

        signals: dict[str, float] = {}
        if tool_name:
            signals["tool_failure_risk"] = self.predict_tool_risk(tool_name)
        if agent_slug:
            signals["agent_overload_risk"] = self.predict_agent_overload(agent_slug)
        signals["data_quality_risk"] = max(0.0, 1.0 - data_quality_score)
        dep_map = {"healthy": 0.0, "degraded": 0.5, "down": 1.0}
        signals["dependency_degraded"] = dep_map.get(dependency_status, 0.0)

        if not signals:
            return {"risk_score": 0.0, "high_risk": False, "signals": {}, "preemptive_action": None}

        risk_score = max(signals.values())
        threshold = float(self._config.get("high_risk_threshold", 0.7))
        high_risk = risk_score >= threshold

        preemptive_action = None
        if high_risk:
            actions = self._config.get("preemptive_actions", {})
            top_signal = max(signals, key=signals.get)
            preemptive_action = actions.get(top_signal)

        return {
            "risk_score": round(risk_score, 4),
            "high_risk": high_risk,
            "signals": {k: round(v, 4) for k, v in signals.items()},
            "preemptive_action": preemptive_action,
        }


_failure_predictor: FailurePredictor | None = None


def get_failure_predictor(config: dict[str, Any] | None = None) -> FailurePredictor:
    global _failure_predictor
    if _failure_predictor is None or config is not None:
        _failure_predictor = FailurePredictor(config)
    return _failure_predictor


__all__ = ["FailurePredictor", "get_failure_predictor"]