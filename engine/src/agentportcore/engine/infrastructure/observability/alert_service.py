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


async def _send_email_alert(
    *,
    title: str,
    message: str,
    category: AlertCategory,
    severity: AlertSeverity,
    extra: dict | None = None,
) -> bool:
    """发送邮件告警 — 支持 SMTP."""
    from agentportcore.engine.config.settings import get_settings

    settings = get_settings()
    if not settings.alert_email_enabled:
        return False
    if not settings.alert_email_smtp_host or not settings.alert_email_from or not settings.alert_email_to:
        logger.debug("[alert] email not configured, skipping")
        return False

    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    severity_label = {
        AlertSeverity.INFO: "INFO",
        AlertSeverity.WARNING: "WARNING",
        AlertSeverity.ERROR: "ERROR",
        AlertSeverity.CRITICAL: "CRITICAL",
    }.get(severity, "WARNING")

    lines = [
        f"类别: {category.value}",
        f"严重级别: {severity_label}",
        f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"详情: {message}",
    ]
    if extra:
        for k, v in extra.items():
            lines.append(f"{k}: {v}")
    body = "\n".join(lines)

    msg = MIMEMultipart()
    msg["From"] = settings.alert_email_from
    msg["To"] = ", ".join(settings.alert_email_to)
    msg["Subject"] = f"[{severity_label}] {title}"
    msg.attach(MIMEText(body, "plain", "utf-8"))

    try:
        with smtplib.SMTP(settings.alert_email_smtp_host, settings.alert_email_smtp_port, timeout=10) as server:
            if settings.alert_email_smtp_username and settings.alert_email_smtp_password:
                server.starttls()
                server.login(settings.alert_email_smtp_username, settings.alert_email_smtp_password)
            server.sendmail(settings.alert_email_from, settings.alert_email_to, msg.as_string())
        logger.info(f"[alert] email sent category={category.value} severity={severity.value}")
        return True
    except Exception as exc:
        logger.warning(f"[alert] email delivery failed: {exc}")
        return False


async def send_alert(
    *,
    title: str,
    message: str,
    category: AlertCategory,
    severity: AlertSeverity = AlertSeverity.ERROR,
    extra: dict | None = None,
) -> bool:
    """发送告警到配置的 webhook (飞书/钉钉/企业微信兼容) + 邮件.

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
                await _send_email_alert(
                    title=title, message=message, category=category, severity=severity, extra=extra
                )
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


# ── 全链路根因辅助定位 (实施方案 monitoring.alerting.root_cause_assisted) ──

_ERROR_CATEGORY_RECOMMENDATIONS: dict[ErrorCategory, str] = {
    ErrorCategory.TOOL_FAILURE: (
        "建议: 1) 检查工具注册与参数 schema 是否匹配; "
        "2) 查看工具执行日志确认超时/异常; "
        "3) 触发 failure_prediction.preemptive_action=pre_switch_alternate_tool."
    ),
    ErrorCategory.AGENT_EXCEPTION: (
        "建议: 1) 检查 LLM 模型状态与 Token 预算; "
        "2) 查看 LangGraph 节点报错与循环次数; "
        "3) 确认 planner 输出格式是否通过 quality_gate."
    ),
    ErrorCategory.DATA_ERROR: (
        "建议: 1) 校验上游数据完整性与 schema; "
        "2) 检查 knowledge_chunks 索引是否有效; "
        "3) 触发 pre_validate_upstream 预防性动作."
    ),
    ErrorCategory.EXTERNAL_DEPENDENCY: (
        "建议: 1) 检查 PG/Redis/外部 API 连通性; "
        "2) 查看 SplitBrainProtector 是否检测到脑裂; "
        "3) 触发 pre_use_cached_or_degrade 降级."
    ),
}


@dataclass
class RootCauseResult:
    """根因分析结果."""
    category: ErrorCategory
    confidence: float
    root_cause: str
    recommendation: str
    related_checkpoints: list[str]
    trace_id: str | None


class RootCauseAnalyzer:
    """全链路根因辅助定位 — 错误四分类 + checkpoint/Trace 关联 + 修复建议.

    依据:
      - error_categories: 工具/Agent/数据/外部依赖 四分类
      - checkpoint_id / trace_id: 关联执行上下文
      - 历史同类错误频次: 提升置信度
    """

    def __init__(self) -> None:
        self._error_history: dict[str, list[float]] = {}
        self._max_history = 100

    def record_error(self, error_key: str) -> None:
        """记录错误历史, 用于频次加权."""
        now = time.time()
        history = self._error_history.setdefault(error_key, [])
        history.append(now)
        if len(history) > self._max_history:
            history.pop(0)

    def analyze(
        self,
        *,
        error_message: str,
        error_type: str | None = None,
        checkpoint_id: str | None = None,
        trace_id: str | None = None,
    ) -> RootCauseResult:
        """分析根因.

        Args:
            error_message: 错误消息
            error_type: 异常类型名
            checkpoint_id: 关联的 checkpoint ID
            trace_id: 关联的 trace ID

        Returns:
            RootCauseResult
        """
        category = classify_error(error_message, error_type)
        error_key = f"{category.value}:{error_type or 'unknown'}"
        self.record_error(error_key)

        recent = self._error_history.get(error_key, [])
        recent_count = len([t for t in recent if time.time() - t < 300])
        confidence = min(0.95, 0.6 + recent_count * 0.05)

        recommendation = _ERROR_CATEGORY_RECOMMENDATIONS.get(category, "请检查系统日志与监控指标.")
        root_cause = (
            f"错误分类为 [{category.value}], "
            f"近 5 分钟同类错误 {recent_count} 次. "
            f"建议: {recommendation}"
        )

        related = [checkpoint_id] if checkpoint_id else []

        return RootCauseResult(
            category=category,
            confidence=round(confidence, 2),
            root_cause=root_cause,
            recommendation=recommendation,
            related_checkpoints=related,
            trace_id=trace_id,
        )

    async def analyze_and_alert(
        self,
        *,
        title: str,
        error_message: str,
        error_type: str | None = None,
        checkpoint_id: str | None = None,
        trace_id: str | None = None,
        extra: dict | None = None,
    ) -> bool:
        """分析根因并发送告警 (含根因定位信息)."""
        result = self.analyze(
            error_message=error_message,
            error_type=error_type,
            checkpoint_id=checkpoint_id,
            trace_id=trace_id,
        )
        alert_extra = dict(extra or {})
        alert_extra["root_cause"] = result.root_cause
        alert_extra["root_cause_confidence"] = result.confidence
        alert_extra["error_category"] = result.category.value
        if result.related_checkpoints:
            alert_extra["related_checkpoints"] = result.related_checkpoints
        if result.trace_id:
            alert_extra["trace_id"] = result.trace_id

        return await send_alert(
            title=title,
            message=error_message,
            category=AlertCategory.WORKER_FAILURE,
            severity=AlertSeverity.ERROR,
            extra=alert_extra,
        )


_root_cause_analyzer: RootCauseAnalyzer | None = None


def get_root_cause_analyzer() -> RootCauseAnalyzer:
    global _root_cause_analyzer
    if _root_cause_analyzer is None:
        _root_cause_analyzer = RootCauseAnalyzer()
    return _root_cause_analyzer
