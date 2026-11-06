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


class ErrorCategory(str, Enum):
    """错误四分类 — 实施方案 alerting.error_categories."""
    TOOL_FAILURE = "tool_failure"
    AGENT_EXCEPTION = "agent_exception"
    DATA_ERROR = "data_error"
    EXTERNAL_DEPENDENCY = "external_dependency"


_ERROR_CATEGORY_PATTERNS: dict[ErrorCategory, list[str]] = {
    ErrorCategory.TOOL_FAILURE: [
        "tool_error", "tool_timeout", "tool_not_found", "tool_execution_failed",
        "ToolNode", "tool_call", "invalid_tool",
    ],
    ErrorCategory.AGENT_EXCEPTION: [
        "agent_error", "agent_timeout", "llm_error", "model_error",
        "LangGraph", "graph_error", "node_error", "agent_loop",
    ],
    ErrorCategory.DATA_ERROR: [
        "data_error", "validation_error", "schema_error", "parse_error",
        "json_decode", "data_missing", "data_corrupt",
    ],
    ErrorCategory.EXTERNAL_DEPENDENCY: [
        "connection_error", "timeout", "network", "http_error",
        "api_error", "service_unavailable", "503", "502", "504",
        "postgres", "redis", "database",
    ],
}


def classify_error(error_message: str, error_type: str | None = None) -> ErrorCategory:
    """将错误分类到四分类之一.

    Args:
        error_message: 错误消息
        error_type: 异常类型名 (可选)

    Returns:
        ErrorCategory
    """
    combined = f"{error_type or ''} {error_message}".lower()
    for category, patterns in _ERROR_CATEGORY_PATTERNS.items():
        if any(p.lower() in combined for p in patterns):
            return category
    return ErrorCategory.AGENT_EXCEPTION


def associate_checkpoint_trace(extra: dict | None = None) -> dict:
    """关联 checkpoint ID 和 Trace ID 到告警上下文, 便于根因定位.

    Args:
        extra: 现有 extra dict

    Returns:
        增强后的 extra dict
    """
    extra = extra or {}
    try:
        from agentportcore.engine.infrastructure.observability.tracing import get_current_trace_id
        trace_id = get_current_trace_id()
        if trace_id:
            extra["trace_id"] = trace_id
    except Exception:
        pass
    checkpoint_id = extra.get("checkpoint_id") or extra.get("thread_id")
    if checkpoint_id:
        extra["checkpoint_id"] = checkpoint_id
    return extra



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