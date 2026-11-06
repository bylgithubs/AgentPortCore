from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum

import httpx
from loguru import logger


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AlertCategory(str, Enum):
    ERROR_RATE = "error_rate"
    LATENCY = "latency"
    TOKEN_BUDGET = "token_budget"
    WORKER_FAILURE = "worker_failure"
    PG_UNAVAILABLE = "pg_unavailable"
    PLAN_REPLAN_OSCILLATION = "plan_replan_oscillation"
    SLO_BREACH = "slo_breach"
    TOOL_UNHEALTHY = "tool_unhealthy"
    CONFIG_CANARY_ROLLBACK = "config_canary_rollback"


@dataclass
class AlertState:
    category_last_sent: dict[str, float] = field(default_factory=dict)
    consecutive_failures: dict[str, int] = field(default_factory=dict)


_alert_state = AlertState()


def _format_feishu_message(
    *, title: str, severity: AlertSeverity, category: AlertCategory, message: str, extra: dict | None = None
) -> dict:
    severity_emoji = {
        AlertSeverity.INFO: "ℹ️",
        AlertSeverity.WARNING: "⚠️",
        AlertSeverity.ERROR: "❌",
        AlertSeverity.CRITICAL: "🚨",
    }.get(severity, "⚠️")

    lines = [
        f"{severity_emoji} **{title}**",
        f"- 类别: `{category.value}`",
        f"- 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 详情: {message}",
    ]
    if extra:
        for k, v in extra.items():
            lines.append(f"- {k}: {v}")

    return {
        "msg_type": "interactive",
        "card": {
            "header": {"title": {"tag": "plain_text", "content": f"{severity_emoji} {title}"}},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}],
        },
    }


def _format_generic_message(
    *, title: str, severity: AlertSeverity, category: AlertCategory, message: str, extra: dict | None = None
) -> dict:
    return {
        "title": title,
        "severity": severity.value,
        "category": category.value,
        "message": message,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "extra": extra or {},
    }


async def send_alert(
    *,
    title: str,
    message: str,
    category: AlertCategory,
    severity: AlertSeverity = AlertSeverity.ERROR,
    extra: dict | None = None,
) -> bool:
    """发送告警到配置的 webhook (飞书/钉钉/企业微信兼容).

    带冷却机制避免告警风暴. 连续失败超阈值时升级严重级别.
    """
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if not settings.alert_enabled or not settings.alert_webhook_url:
        return False

    now = time.time()
    last_sent = _alert_state.category_last_sent.get(category.value, 0.0)
    if now - last_sent < settings.alert_cooldown_seconds:
        logger.debug(f"[alert] suppressed (cooldown) category={category.value}")
        return False

    consecutive = _alert_state.consecutive_failures.get(category.value, 0)
    if consecutive >= settings.alert_consecutive_failures_threshold:
        if severity in (AlertSeverity.INFO, AlertSeverity.WARNING):
            severity = AlertSeverity.ERROR
        elif severity == AlertSeverity.ERROR:
            severity = AlertSeverity.CRITICAL

    url = settings.alert_webhook_url
    if "feishu.cn" in url or "larksuite.com" in url:
        body = _format_feishu_message(
            title=title, severity=severity, category=category, message=message, extra=extra
        )
    else:
        body = _format_generic_message(
            title=title, severity=severity, category=category, message=message, extra=extra
        )

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=body)
            if resp.status_code < 300:
                _alert_state.category_last_sent[category.value] = now
                _alert_state.consecutive_failures[category.value] = 0
                logger.info(f"[alert] sent category={category.value} severity={severity.value}")
                return True
            logger.warning(f"[alert] webhook returned {resp.status_code}: {resp.text[:200]}")
    except Exception as exc:
        logger.warning(f"[alert] webhook delivery failed: {exc}")

    _alert_state.consecutive_failures[category.value] = consecutive + 1
    return False


def fire_and_forget_alert(**kwargs) -> None:
    """异步发送告警, 不阻塞调用方."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(send_alert(**kwargs))
        else:
            asyncio.run(send_alert(**kwargs))
    except RuntimeError:
        pass
