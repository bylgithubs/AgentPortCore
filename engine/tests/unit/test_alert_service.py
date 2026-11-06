from __future__ import annotations

import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agentportcore.engine.infrastructure.observability.alert_service import (
    AlertCategory,
    AlertSeverity,
    ErrorCategory,
    RootCauseAnalyzer,
    RootCauseResult,
    associate_checkpoint_trace,
    classify_error,
    send_alert,
)


class TestClassifyError:
    def test_tool_failure(self):
        assert classify_error("tool_timeout calling search", "ToolTimeoutError") == ErrorCategory.TOOL_FAILURE

    def test_agent_exception(self):
        assert classify_error("model_error rate limit", "RateLimitError") == ErrorCategory.AGENT_EXCEPTION

    def test_data_error(self):
        assert classify_error("json_decode failed", "ValueError") == ErrorCategory.DATA_ERROR

    def test_external_dependency(self):
        assert classify_error("connection_error redis", "ConnectionError") == ErrorCategory.EXTERNAL_DEPENDENCY

    def test_fallback_to_agent_exception(self):
        assert classify_error("something broke", "RuntimeError") == ErrorCategory.AGENT_EXCEPTION


class TestAssociateCheckpointTrace:
    def test_uses_thread_id_when_no_checkpoint(self):
        extra = associate_checkpoint_trace({"thread_id": "thread-123"})
        assert extra["checkpoint_id"] == "thread-123"

    def test_prefers_explicit_checkpoint_id(self):
        extra = associate_checkpoint_trace({"checkpoint_id": "cp-1", "thread_id": "thread-123"})
        assert extra["checkpoint_id"] == "cp-1"

    def test_attaches_trace_id_when_available(self):
        fake_tracing = types.ModuleType("agentportcore.engine.infrastructure.observability.tracing")
        fake_tracing.get_current_trace_id = lambda: "trace-xyz"
        with patch.dict(sys.modules, {"agentportcore.engine.infrastructure.observability.tracing": fake_tracing}):
            extra = associate_checkpoint_trace({"checkpoint_id": "cp-1"})
        assert extra["trace_id"] == "trace-xyz"

    def test_trace_import_failure_swallowed(self):
        with patch.dict("sys.modules", {"agentportcore.engine.infrastructure.observability.tracing": None}):
            extra = associate_checkpoint_trace({"checkpoint_id": "cp-1"})
        assert extra["checkpoint_id"] == "cp-1"
        assert "trace_id" not in extra


class TestRootCauseAnalyzer:
    def test_analyze_basic(self):
        analyzer = RootCauseAnalyzer()
        result = analyzer.analyze(
            error_message="tool_timeout when calling web_search",
            error_type="ToolTimeout",
            checkpoint_id="cp_123",
            trace_id="trace_456",
        )
        assert isinstance(result, RootCauseResult)
        assert result.category == ErrorCategory.TOOL_FAILURE
        assert result.confidence >= 0.6
        assert "cp_123" in result.related_checkpoints
        assert result.trace_id == "trace_456"
        assert result.recommendation

    def test_confidence_increases_with_recent_errors(self):
        analyzer = RootCauseAnalyzer()
        r1 = analyzer.analyze(error_message="tool_timeout", error_type="ToolTimeout")
        for _ in range(5):
            analyzer.analyze(error_message="tool_timeout", error_type="ToolTimeout")
        r6 = analyzer.analyze(error_message="tool_timeout", error_type="ToolTimeout")
        assert r6.confidence > r1.confidence

    def test_confidence_capped_at_095(self):
        analyzer = RootCauseAnalyzer()
        for _ in range(100):
            analyzer.analyze(error_message="tool_timeout", error_type="ToolTimeout")
        result = analyzer.analyze(error_message="tool_timeout", error_type="ToolTimeout")
        assert result.confidence <= 0.95

    def test_record_error_caps_history(self):
        analyzer = RootCauseAnalyzer()
        analyzer._max_history = 3
        for _ in range(10):
            analyzer.record_error("key")
        assert len(analyzer._error_history["key"]) == 3

    @pytest.mark.asyncio
    async def test_analyze_and_alert_success(self):
        analyzer = RootCauseAnalyzer()
        with patch("agentportcore.engine.infrastructure.observability.alert_service.send_alert", new=AsyncMock(return_value=True)) as mock_send:
            ok = await analyzer.analyze_and_alert(
                title="test alert",
                error_message="connection_error postgres",
                error_type="ConnectionError",
                checkpoint_id="cp-1",
                trace_id="trace-1",
            )
        assert ok is True
        mock_send.assert_awaited_once()
        kwargs = mock_send.call_args.kwargs
        assert kwargs["category"] == AlertCategory.WORKER_FAILURE
        assert kwargs["extra"]["root_cause"]
        assert kwargs["extra"]["error_category"] == ErrorCategory.EXTERNAL_DEPENDENCY.value
        assert kwargs["extra"]["related_checkpoints"] == ["cp-1"]

    @pytest.mark.asyncio
    async def test_analyze_and_alert_error_category_mapping(self):
        analyzer = RootCauseAnalyzer()
        cases = [
            ("tool_timeout", "ToolTimeout", ErrorCategory.TOOL_FAILURE),
            ("model_error", "RateLimitError", ErrorCategory.AGENT_EXCEPTION),
            ("json_decode failed", "ValueError", ErrorCategory.DATA_ERROR),
            ("connection_error redis", "ConnectionError", ErrorCategory.EXTERNAL_DEPENDENCY),
        ]
        for msg, etype, expected_category in cases:
            with patch("agentportcore.engine.infrastructure.observability.alert_service.send_alert", new=AsyncMock(return_value=True)) as mock_send:
                ok = await analyzer.analyze_and_alert(title="t", error_message=msg, error_type=etype)
            assert ok is True
            assert mock_send.call_args.kwargs["extra"]["error_category"] == expected_category.value


class TestSendAlert:
    @pytest.mark.asyncio
    async def test_disabled_returns_false(self):
        settings = MagicMock()
        settings.alert_enabled = False
        settings.alert_webhook_url = None
        with patch("agentportcore.engine.config.settings.get_settings", return_value=settings):
            ok = await send_alert(title="t", message="m", category=AlertCategory.ERROR_RATE)
        assert ok is False

    @pytest.mark.asyncio
    async def test_cooldown_suppresses(self):
        settings = MagicMock()
        settings.alert_enabled = True
        settings.alert_webhook_url = "http://example.com/hook"
        settings.alert_cooldown_seconds = 300
        settings.alert_consecutive_failures_threshold = 5

        import time as _time

        from agentportcore.engine.infrastructure.observability.alert_service import _alert_state
        _alert_state.category_last_sent[AlertCategory.ERROR_RATE.value] = _time.time()

        with patch("agentportcore.engine.config.settings.get_settings", return_value=settings):
            ok = await send_alert(title="t", message="m", category=AlertCategory.ERROR_RATE)
        assert ok is False
