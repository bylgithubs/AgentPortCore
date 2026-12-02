from __future__ import annotations

from typing import Any

from agentportcore.engine.infrastructure.observability.alert_service import (
    AlertCategory,
    AlertSeverity,
    fire_and_forget_alert,
)
from loguru import logger


def check_error_rate_alert(total: int, errors: int) -> None:
    """错误率超阈值时触发 ERROR_RATE 告警."""
    from agentportcore.engine.config.settings import get_settings

    if total <= 0:
        return
    settings = get_settings()
    rate = errors / total
    if rate >= settings.alert_error_rate_threshold:
        fire_and_forget_alert(
            title=f"Error rate exceeded threshold: {rate:.1%}",
            message=f"{errors}/{total} runs failed (threshold: {settings.alert_error_rate_threshold:.1%})",
            category=AlertCategory.ERROR_RATE,
            severity=AlertSeverity.ERROR,
            extra={"error_rate": round(rate, 4), "total": total, "errors": errors},
        )


def check_latency_alert(label: str, latency_ms: float) -> None:
    """单次延迟超 P95 阈值时触发 LATENCY 告警."""
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if latency_ms >= settings.alert_latency_p95_threshold_ms:
        fire_and_forget_alert(
            title=f"High latency detected: {label}",
            message=f"latency={latency_ms:.0f}ms exceeded threshold {settings.alert_latency_p95_threshold_ms}ms",
            category=AlertCategory.LATENCY,
            severity=AlertSeverity.WARNING,
            extra={"label": label, "latency_ms": round(latency_ms, 1)},
        )


def check_token_budget_alert(used: int, limit: int, run_id: str = "") -> None:
    """Token 预算使用率超阈值时触发 TOKEN_BUDGET 告警."""
    from agentportcore.engine.config.settings import get_settings

    if limit <= 0:
        return
    settings = get_settings()
    usage_pct = (used / limit) * 100.0
    if usage_pct >= settings.alert_token_budget_alert_pct:
        fire_and_forget_alert(
            title=f"Token budget nearly exhausted: {usage_pct:.1f}%",
            message=f"run={run_id or 'N/A'} used {used}/{limit} tokens ({usage_pct:.1f}%)",
            category=AlertCategory.TOKEN_BUDGET,
            severity=AlertSeverity.WARNING if usage_pct < 95 else AlertSeverity.CRITICAL,
            extra={"run_id": run_id, "used": used, "limit": limit, "usage_pct": round(usage_pct, 2)},
        )


def check_slo_breach_alert(slo_name: str, value: float, threshold: float, run_id: str = "") -> None:
    """SLO 指标不达标时触发 SLO_BREACH 告警."""
    if value < threshold:
        fire_and_forget_alert(
            title=f"SLO breach: {slo_name}",
            message=f"{slo_name}={value:.4f} below threshold {threshold}",
            category=AlertCategory.SLO_BREACH,
            severity=AlertSeverity.CRITICAL,
            extra={"slo": slo_name, "value": round(value, 4), "threshold": threshold, "run_id": run_id},
        )
