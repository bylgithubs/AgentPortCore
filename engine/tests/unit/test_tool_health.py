from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agentportcore.engine.planning.tool_health import (
    DEFAULT_HEALTH_CONFIG,
    ToolHealthChecker,
    ToolSchemaWatcher,
    get_schema_watcher,
    get_tool_health_checker,
)


@pytest.fixture
def checker() -> ToolHealthChecker:
    return ToolHealthChecker(config={**DEFAULT_HEALTH_CONFIG, "check_interval_seconds": 0.01})


class TestToolHealthCheckerInit:
    def test_default_config_loaded(self):
        with patch("agentportcore.engine.planning.tool_health._load_health_config", return_value=DEFAULT_HEALTH_CONFIG):
            c = ToolHealthChecker()
        assert c._config == DEFAULT_HEALTH_CONFIG
        assert c._running is False
        assert c._task is None

    def test_is_running_property(self, checker: ToolHealthChecker):
        assert checker.is_running is False


class TestToolHealthCheckerStartStop:
    @pytest.mark.asyncio
    async def test_start_when_disabled_does_nothing(self):
        c = ToolHealthChecker(config={**DEFAULT_HEALTH_CONFIG, "enabled": False})
        await c.start()
        assert c.is_running is False

    @pytest.mark.asyncio
    async def test_start_when_already_running_returns(self, checker: ToolHealthChecker):
        checker._running = True
        await checker.start()
        assert checker._task is None

    @pytest.mark.asyncio
    async def test_start_creates_task(self, checker: ToolHealthChecker):
        with patch.object(checker, "_check_loop", new_callable=AsyncMock):
            await checker.start()
            assert checker.is_running is True
            assert checker._task is not None
            await checker.stop()

    @pytest.mark.asyncio
    async def test_stop_cancels_task(self, checker: ToolHealthChecker):
        checker._running = True
        checker._task = asyncio.create_task(asyncio.sleep(10))
        await checker.stop()
        assert checker.is_running is False
        assert checker._task is None


class TestCheckLoop:
    @pytest.mark.asyncio
    async def test_check_loop_handles_exception(self, checker: ToolHealthChecker):
        checker._running = True
        call_count = {"n": 0}

        async def fake_check_all():
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise RuntimeError("boom")
            checker._running = False

        with patch.object(checker, "check_all_tools", side_effect=fake_check_all):
            await checker._check_loop()
        assert call_count["n"] == 2


class TestCheckAllTools:
    @pytest.mark.asyncio
    async def test_check_all_tools_skips_no_id(self, checker: ToolHealthChecker):
        tool = MagicMock()
        tool.tool_id = None
        tool.name = None
        fake_registry = MagicMock()
        fake_registry.list_all = MagicMock(return_value=[tool])
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            results = await checker.check_all_tools()
        assert results == {}

    @pytest.mark.asyncio
    async def test_check_all_tools_with_ids(self, checker: ToolHealthChecker):
        tool = MagicMock()
        tool.tool_id = "t1"
        fake_registry = MagicMock()
        fake_registry.list_all = MagicMock(return_value=[tool])
        with patch.object(checker, "check_tool", new_callable=AsyncMock) as mock_check:
            mock_check.return_value = True
            with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
                results = await checker.check_all_tools()
        assert results == {"t1": True}

    @pytest.mark.asyncio
    async def test_check_all_tools_registry_import_fails(self, checker: ToolHealthChecker):
        import sys

        saved = sys.modules.pop("agentportcore.engine.interfaces.tool_registry", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.interfaces.tool_registry": None}):
                results = await checker.check_all_tools()
            assert results == {}
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.interfaces.tool_registry"] = saved


class TestCheckTool:
    @pytest.mark.asyncio
    async def test_tool_not_found_records_failure(self, checker: ToolHealthChecker):
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=None)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            healthy = await checker.check_tool("missing")
        assert healthy is False
        assert checker._failure_counts["missing"] == 1

    @pytest.mark.asyncio
    async def test_tool_no_callable_records_success(self, checker: ToolHealthChecker):
        tool = MagicMock()
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool)
        fake_registry.get_callable = MagicMock(return_value=None)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            healthy = await checker.check_tool("t1")
        assert healthy is True
        assert checker._success_counts["t1"] == 1

    @pytest.mark.asyncio
    async def test_tool_with_health_check_healthy(self, checker: ToolHealthChecker):
        tool = MagicMock()
        tool.health_check = AsyncMock(return_value=True)
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool)
        fake_registry.get_callable = MagicMock(return_value=lambda: None)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            healthy = await checker.check_tool("t1")
        assert healthy is True

    @pytest.mark.asyncio
    async def test_tool_with_health_check_unhealthy(self, checker: ToolHealthChecker):
        tool = MagicMock()
        tool.health_check = AsyncMock(return_value=False)
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool)
        fake_registry.get_callable = MagicMock(return_value=lambda: None)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            await checker.check_tool("t1")
        assert checker._failure_counts["t1"] == 1

    @pytest.mark.asyncio
    async def test_tool_health_check_timeout(self, checker: ToolHealthChecker):
        tool = MagicMock()

        async def slow():
            await asyncio.sleep(10)

        tool.health_check = slow
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool)
        fake_registry.get_callable = MagicMock(return_value=lambda: None)
        c = ToolHealthChecker(
            config={
                **DEFAULT_HEALTH_CONFIG,
                "ping_timeout_seconds": 0.01,
                "unhealthy_threshold_failures": 1,
            }
        )
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            healthy = await c.check_tool("t1")
        assert healthy is False
        assert c._failure_counts["t1"] == 1

    @pytest.mark.asyncio
    async def test_tool_health_check_exception(self, checker: ToolHealthChecker):
        tool = MagicMock()
        tool.health_check = AsyncMock(side_effect=RuntimeError("check failed"))
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool)
        fake_registry.get_callable = MagicMock(return_value=lambda: None)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            healthy = await checker.check_tool("t1")
        assert healthy is True


class TestRecordFailure:
    def test_failure_below_threshold_no_status_change(self, checker: ToolHealthChecker):
        checker._record_failure("t1")
        assert "t1" not in checker._health_status

    def test_failure_above_threshold_marks_unhealthy(self, checker: ToolHealthChecker):
        checker._record_failure("t1")
        checker._record_failure("t1")
        checker._record_failure("t1")
        assert checker._health_status["t1"] is False

    def test_failure_triggers_alert_when_was_healthy(self, checker: ToolHealthChecker):
        with patch(
            "agentportcore.engine.infrastructure.observability.alert_service.fire_and_forget_alert"
        ) as mock_alert:
            checker._record_failure("t1")
            checker._record_failure("t1")
            checker._record_failure("t1")
        mock_alert.assert_called_once()

    def test_failure_no_alert_when_already_unhealthy(self, checker: ToolHealthChecker):
        checker._health_status["t1"] = False
        with patch(
            "agentportcore.engine.infrastructure.observability.alert_service.fire_and_forget_alert"
        ) as mock_alert:
            checker._record_failure("t1")
            checker._record_failure("t1")
            checker._record_failure("t1")
        mock_alert.assert_not_called()

    def test_failure_alert_import_error_swallowed(self, checker: ToolHealthChecker):
        import sys

        saved = sys.modules.pop("agentportcore.engine.infrastructure.observability.alert_service", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.infrastructure.observability.alert_service": None}):
                checker._record_failure("t1")
                checker._record_failure("t1")
                checker._record_failure("t1")
            assert checker._health_status["t1"] is False
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.infrastructure.observability.alert_service"] = saved


class TestRecordSuccess:
    def test_success_below_threshold_no_status(self, checker: ToolHealthChecker):
        checker._success_counts["t1"] = 0
        checker._config["healthy_threshold_successes"] = 3
        checker._record_success("t1")
        assert "t1" not in checker._health_status

    def test_success_above_threshold_marks_healthy(self, checker: ToolHealthChecker):
        checker._health_status["t1"] = False
        checker._record_success("t1")
        assert checker._health_status["t1"] is True

    def test_success_resets_failure_count(self, checker: ToolHealthChecker):
        checker._failure_counts["t1"] = 5
        checker._record_success("t1")
        assert checker._failure_counts["t1"] == 0


class TestPublishHealth:
    @pytest.mark.asyncio
    async def test_publish_to_redis(self, checker: ToolHealthChecker):
        fake_client = MagicMock()
        fake_client.set = AsyncMock()
        with patch(
            "agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock
        ) as mock_get:
            mock_get.return_value = fake_client
            checker._publish_health("t1", True)
            await asyncio.sleep(0.01)
        fake_client.set.assert_called_once_with("tool:health:t1", "true", ex=300)

    @pytest.mark.asyncio
    async def test_publish_redis_none_skipped(self, checker: ToolHealthChecker):
        with patch(
            "agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock
        ) as mock_get:
            mock_get.return_value = None
            checker._publish_health("t1", False)
            await asyncio.sleep(0.01)

    @pytest.mark.asyncio
    async def test_publish_redis_exception_swallowed(self, checker: ToolHealthChecker):
        with patch(
            "agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock
        ) as mock_get:
            mock_get.side_effect = RuntimeError("redis down")
            checker._publish_health("t1", True)
            await asyncio.sleep(0.01)


class TestHealthStatusGetters:
    def test_get_health_status_default_true(self, checker: ToolHealthChecker):
        assert checker.get_health_status("unknown") is True

    def test_get_health_status_returns_stored(self, checker: ToolHealthChecker):
        checker._health_status["t1"] = False
        assert checker.get_health_status("t1") is False

    def test_get_all_status(self, checker: ToolHealthChecker):
        checker._health_status = {"t1": True, "t2": False}
        assert checker.get_all_status() == {"t1": True, "t2": False}

    def test_get_stats(self, checker: ToolHealthChecker):
        checker._health_status = {"t1": True, "t2": False}
        stats = checker.get_stats()
        assert stats["running"] is False
        assert stats["total_tools"] == 2
        assert stats["unhealthy_count"] == 1
        assert stats["config"] == checker._config


class TestGetToolHealthChecker:
    def test_singleton(self):
        with patch("agentportcore.engine.planning.tool_health._checker_instance", None):
            c1 = get_tool_health_checker()
            c2 = get_tool_health_checker()
            assert c1 is c2


class TestToolSchemaWatcher:
    def test_fingerprint_with_args_schema(self):
        w = ToolSchemaWatcher()
        tool = MagicMock()
        tool.args_schema = {"type": "object"}
        fp1 = w._fingerprint(tool)
        fp2 = w._fingerprint(tool)
        assert fp1 == fp2
        assert len(fp1) == 16

    def test_fingerprint_differs_on_schema_change(self):
        w = ToolSchemaWatcher()
        tool1 = MagicMock()
        tool1.args_schema = {"type": "object"}
        tool2 = MagicMock()
        tool2.args_schema = {"type": "array"}
        assert w._fingerprint(tool1) != w._fingerprint(tool2)

    @pytest.mark.asyncio
    async def test_refresh_first_time_no_change(self):
        w = ToolSchemaWatcher()
        tool = MagicMock()
        tool.args_schema = {"type": "object"}
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            changed = await w.refresh_if_mismatch("task1", ["t1"])
        assert changed is False
        assert w.is_affected("task1") is False

    @pytest.mark.asyncio
    async def test_refresh_detects_schema_change(self):
        w = ToolSchemaWatcher()
        tool_v1 = MagicMock()
        tool_v1.args_schema = {"type": "object", "v": 1}
        tool_v2 = MagicMock()
        tool_v2.args_schema = {"type": "object", "v": 2}

        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=tool_v1)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            await w.refresh_if_mismatch("task1", ["t1"])

        fake_registry.get = MagicMock(return_value=tool_v2)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            changed = await w.refresh_if_mismatch("task1", ["t1"])
        assert changed is True
        assert w.is_affected("task1") is True

    @pytest.mark.asyncio
    async def test_refresh_skips_nonexistent_tool(self):
        w = ToolSchemaWatcher()
        fake_registry = MagicMock()
        fake_registry.get = MagicMock(return_value=None)
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry", fake_registry):
            changed = await w.refresh_if_mismatch("task1", ["missing"])
        assert changed is False

    @pytest.mark.asyncio
    async def test_refresh_exception_swallowed(self):
        w = ToolSchemaWatcher()
        import sys

        saved = sys.modules.pop("agentportcore.engine.interfaces.tool_registry", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.interfaces.tool_registry": None}):
                changed = await w.refresh_if_mismatch("task1", ["t1"])
            assert changed is False
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.interfaces.tool_registry"] = saved

    def test_clear_affected(self):
        w = ToolSchemaWatcher()
        w._affected_tasks.add("task1")
        w.clear_affected("task1")
        assert w.is_affected("task1") is False


class TestGetSchemaWatcher:
    def test_singleton(self):
        with patch("agentportcore.engine.planning.tool_health._schema_watcher_instance", None):
            w1 = get_schema_watcher()
            w2 = get_schema_watcher()
            assert w1 is w2


class TestLoadHealthConfig:
    def test_returns_default_when_db_unavailable(self):
        import sys

        saved = sys.modules.pop("agentportcore.engine.config.settings", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.config.settings": None}):
                from agentportcore.engine.planning.tool_health import _load_health_config

                cfg = _load_health_config()
            assert cfg["enabled"] is True
            assert cfg["check_interval_seconds"] == 60
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.config.settings"] = saved
