"""多Agent自主规划 — 生产级模块 E2E 集成测试.

覆盖: config_canary / tool_health / checkpoint_retention / data_retention /
       middlewares (dedup + multi-tenant) / schema_evolution / preflight / streaming.
"""
from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.config_loader.config_canary import (
    ConfigCanaryManager,
    DEFAULT_CANARY_CONFIG,
)
from agentportcore.engine.config_loader.middlewares import (
    MultiTenantIsolationMiddleware,
    RequestDedupMiddleware,
)
from agentportcore.engine.infrastructure.checkpoint.retention import (
    DEFAULT_RETENTION_CONFIG,
    checkpoint_retention_cleanup,
)
from agentportcore.engine.planning.preflight import preflight_dag_validate
from agentportcore.engine.planning.schema_evolution import (
    ToolSchemaWatcher,
    _schema_hash,
)
from agentportcore.engine.planning.tool_health import (
    DEFAULT_HEALTH_CONFIG,
    ToolHealthChecker,
)


class TestConfigCanaryE2E:
    def test_modes_and_routing(self):
        cfg = dict(DEFAULT_CANARY_CONFIG)
        cfg["canary_percent"] = 50
        cfg["min_samples"] = 2
        mgr = ConfigCanaryManager("test", config=cfg)

        assert mgr.should_use_new_config("t1") is False
        mgr._config["mode"] = "on"
        assert mgr.should_use_new_config("t1") is True

        mgr._config["mode"] = "shadow"
        assert mgr.should_use_new_config("t1") is False

        mgr._config["mode"] = "canary"
        results = [mgr.should_use_new_config(f"t{i}") for i in range(100)]
        assert 0 < sum(results) < 100

    def test_auto_rollback_on_high_error_rate(self):
        cfg = dict(DEFAULT_CANARY_CONFIG)
        cfg["mode"] = "on"
        cfg["min_samples"] = 5
        cfg["error_rate_threshold"] = 0.3
        cfg["rollback_cooldown_seconds"] = 60
        mgr = ConfigCanaryManager("test_rollback", config=cfg)

        for _ in range(10):
            mgr.record_result(False)

        assert mgr._is_rollback_active()
        assert mgr.should_use_new_config("t1") is False

    def test_no_rollback_below_threshold(self):
        cfg = dict(DEFAULT_CANARY_CONFIG)
        cfg["mode"] = "on"
        cfg["min_samples"] = 5
        cfg["error_rate_threshold"] = 0.5
        mgr = ConfigCanaryManager("test_stable", config=cfg)

        for _ in range(5):
            mgr.record_result(True)

        assert not mgr._is_rollback_active()

    def test_alert_on_rollback(self):
        cfg = dict(DEFAULT_CANARY_CONFIG)
        cfg["mode"] = "on"
        cfg["min_samples"] = 2
        cfg["error_rate_threshold"] = 0.3
        cfg["rollback_cooldown_seconds"] = 60
        mgr = ConfigCanaryManager("test_alert", config=cfg)

        with patch(
            "agentportcore.engine.infrastructure.observability.alert_service.send_alert",
            new_callable=AsyncMock,
        ) as mock_alert:
            for _ in range(5):
                mgr.record_result(False)
            assert mgr._is_rollback_active()


class TestToolHealthE2E:
    @pytest.mark.asyncio
    async def test_unhealthy_after_threshold(self):
        cfg = dict(DEFAULT_HEALTH_CONFIG)
        cfg["unhealthy_threshold_failures"] = 3
        checker = ToolHealthChecker(config=cfg)

        for _ in range(3):
            checker._record_failure("tool_a")

        assert checker.get_health_status("tool_a") is False

    @pytest.mark.asyncio
    async def test_healthy_after_success(self):
        cfg = dict(DEFAULT_HEALTH_CONFIG)
        cfg["unhealthy_threshold_failures"] = 2
        cfg["healthy_threshold_successes"] = 1
        checker = ToolHealthChecker(config=cfg)

        for _ in range(2):
            checker._record_failure("tool_b")
        assert checker.get_health_status("tool_b") is False

        checker._record_success("tool_b")
        assert checker.get_health_status("tool_b") is True

    @pytest.mark.asyncio
    async def test_alert_on_unhealthy_transition(self):
        cfg = dict(DEFAULT_HEALTH_CONFIG)
        cfg["unhealthy_threshold_failures"] = 2
        checker = ToolHealthChecker(config=cfg)

        with patch(
            "agentportcore.engine.infrastructure.observability.alert_service.fire_and_forget_alert"
        ) as mock_alert:
            for _ in range(2):
                checker._record_failure("tool_c")
            assert mock_alert.called

    @pytest.mark.asyncio
    async def test_start_stop_loop(self):
        cfg = dict(DEFAULT_HEALTH_CONFIG)
        cfg["check_interval_seconds"] = 0.05
        checker = ToolHealthChecker(config=cfg)

        with patch.object(checker, "check_all_tools", new_callable=AsyncMock):
            await checker.start()
            assert checker.is_running
            await asyncio.sleep(0.1)
            await checker.stop()
            assert not checker.is_running


class TestCheckpointRetentionE2E:
    @pytest.mark.asyncio
    async def test_cleanup_disabled(self):
        result = await checkpoint_retention_cleanup(config={"enabled": False})
        assert result["cleaned"] == 0

    @pytest.mark.asyncio
    async def test_cleanup_pg_unavailable(self):
        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            side_effect=Exception("pg down"),
        ):
            result = await checkpoint_retention_cleanup(config={"enabled": True})
            assert result["cleaned"] == 0

    @pytest.mark.asyncio
    async def test_janitor_loop_cancel(self):
        from agentportcore.engine.infrastructure.checkpoint.retention import (
            start_janitor_loop,
            stop_janitor_loop,
        )

        with patch(
            "agentportcore.engine.infrastructure.checkpoint.retention.checkpoint_retention_cleanup",
            new_callable=AsyncMock,
        ):
            task = await start_janitor_loop(interval_seconds=0.05)
            await asyncio.sleep(0.1)
            await stop_janitor_loop(task)
            assert task.done()


class TestDataRetentionE2E:
    @pytest.mark.asyncio
    async def test_cleanup_pg_unavailable(self):
        from agentportcore.engine.infrastructure.audit.data_retention import (
            data_retention_cleanup,
        )

        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            side_effect=Exception("pg down"),
        ):
            result = await data_retention_cleanup()
            assert result["cleaned_total"] == 0

    @pytest.mark.asyncio
    async def test_janitor_loop_cancel(self):
        from agentportcore.engine.infrastructure.audit.data_retention import (
            start_janitor_loop,
            stop_janitor_loop,
        )

        with patch(
            "agentportcore.engine.infrastructure.audit.data_retention.data_retention_cleanup",
            new_callable=AsyncMock,
        ):
            task = await start_janitor_loop(interval_seconds=0.05)
            await asyncio.sleep(0.1)
            await stop_janitor_loop(task)
            assert task.done()


class TestMiddlewareE2E:
    def test_request_dedup(self):
        mw = RequestDedupMiddleware(ttl_seconds=60)
        unique_key = f"test_dedup_{int(time.time() * 1000)}"

        assert mw._get_cache(unique_key) is None
        mw._set_cache(unique_key, {"result": "ok"})
        assert mw._get_cache(unique_key) == {"result": "ok"}

    def test_multi_tenant_isolation(self):
        mw = MultiTenantIsolationMiddleware("tenant_a")
        assert mw._namespace == "tenant:tenant_a"

        request = MagicMock()
        request.state = {}
        mw._inject_tenant(request)
        assert request.state["tenant_id"] == "tenant_a"
        assert request.state["namespace"] == "tenant:tenant_a"

    @pytest.mark.asyncio
    async def test_multi_tenant_awrap(self):
        mw = MultiTenantIsolationMiddleware("tenant_b")
        request = MagicMock()
        request.state = {}
        handler = AsyncMock(return_value="response")

        result = await mw.awrap_model_call(request, handler)
        assert result == "response"
        assert request.state["tenant_id"] == "tenant_b"


class TestSchemaEvolutionE2E:
    def test_schema_hash_stable(self):
        schema1 = {"type": "object", "properties": {"a": {"type": "string"}}}
        schema2 = {"properties": {"a": {"type": "string"}}, "type": "object"}
        assert _schema_hash(schema1) == _schema_hash(schema2)

    def test_schema_hash_change(self):
        schema1 = {"type": "object", "properties": {"a": {"type": "string"}}}
        schema2 = {"type": "object", "properties": {"a": {"type": "integer"}}}
        assert _schema_hash(schema1) != _schema_hash(schema2)

    def test_watcher_detects_change(self):
        watcher = ToolSchemaWatcher(config={"enabled": True, "auto_trigger_replan": False})
        schema_old = {"type": "object", "properties": {"a": {"type": "string"}}}
        watcher._schema_hashes["tool_x"] = _schema_hash(schema_old)

        schema_new = {"type": "object", "properties": {"b": {"type": "int"}}}
        mock_tool = MagicMock()
        mock_tool.tool_id = "tool_x"
        mock_tool.schema = schema_new

        with patch(
            "agentportcore.engine.interfaces.tool_registry.tool_registry.list_all",
            return_value=[mock_tool],
        ):
            changes = watcher.scan_once()
        assert len(changes) == 1
        assert changes[0]["tool_id"] == "tool_x"

    def test_watcher_no_change(self):
        watcher = ToolSchemaWatcher(config={"enabled": True, "auto_trigger_replan": False})
        schema = {"type": "object", "properties": {"a": {"type": "string"}}}
        watcher._schema_hashes["tool_y"] = _schema_hash(schema)

        mock_tool = MagicMock()
        mock_tool.tool_id = "tool_y"
        mock_tool.schema = schema

        with patch(
            "agentportcore.engine.interfaces.tool_registry.tool_registry.list_all",
            return_value=[mock_tool],
        ):
            changes = watcher.scan_once()
        assert len(changes) == 0


class TestPreflightE2E:
    def test_full_preflight_pipeline(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "depends_on": [], "agent_slug": "a", "description": "task 1"},
                {"task_id": "t2", "depends_on": ["t1"], "agent_slug": "b", "description": "task 2"},
                {"task_id": "t3", "depends_on": ["t2"], "agent_slug": "a", "description": "task 3"},
            ],
            "synthesis_task_id": "t3",
        }
        config = {
            "enabled": True,
            "plan_simulation": True,
            "tool_health_simulation": True,
            "resource_simulation": True,
            "critical_path_identification": True,
            "auto_correction": True,
        }
        result = preflight_dag_validate(plan, config=config)
        assert result["valid"] is True
        assert result["critical_path"] == ["t1", "t2", "t3"]

    def test_preflight_detects_cycle(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "depends_on": ["t2"]},
                {"task_id": "t2", "depends_on": ["t1"]},
            ],
            "synthesis_task_id": "t2",
        }
        result = preflight_dag_validate(plan, config={"enabled": True, "auto_correction": False})
        assert result["valid"] is False


class TestStreamingE2E:
    @pytest.mark.asyncio
    async def test_stream_function_exists(self):
        from agentportcore.engine.orchestrator import stream_unified_orchestrator

        assert callable(stream_unified_orchestrator)

    @pytest.mark.asyncio
    async def test_stream_is_async_generator(self):
        import inspect

        from agentportcore.engine.orchestrator import stream_unified_orchestrator

        assert inspect.isasyncgenfunction(stream_unified_orchestrator)


class TestAlertCategoryExpansion:
    def test_new_alert_categories_exist(self):
        from agentportcore.engine.infrastructure.observability.alert_service import (
            AlertCategory,
        )

        assert AlertCategory.TOOL_UNHEALTHY
        assert AlertCategory.CONFIG_CANARY_ROLLBACK


class TestWorkerScalingE2E:
    """Worker 水平扩缩容决策测试 (实施方案 10.6)."""

    def _make(self, **overrides):
        from agentportcore.engine.infrastructure.worker_scaling import WorkerScalingManager

        cfg = dict(WorkerScalingManager.DEFAULT_CONFIG)
        cfg.update(overrides)
        return WorkerScalingManager(config=cfg)

    def test_scale_up_when_queue_backlog_exceeds_threshold(self):
        mgr = self._make(scale_up_queue_threshold=10, min_workers=1, max_workers=10)
        decision = mgr.decide_scaling(
            queue_backlog=50,
            active_workers=2,
            idle_workers=0,
        )
        assert decision["action"] == "scale_up"
        assert decision["target_workers"] > 2

    def test_hold_when_queue_within_normal_range(self):
        mgr = self._make(scale_up_queue_threshold=50)
        decision = mgr.decide_scaling(
            queue_backlog=10,
            active_workers=3,
            idle_workers=0,
        )
        assert decision["action"] == "hold"
        assert decision["target_workers"] == 3

    def test_scale_down_when_worker_idle_too_long(self):
        mgr = self._make(scale_down_idle_seconds=60, min_workers=1)
        decision = mgr.decide_scaling(
            queue_backlog=0,
            active_workers=3,
            idle_workers=1,
            longest_idle_seconds=120,
        )
        assert decision["action"] == "scale_down"
        assert decision["target_workers"] == 2

    def test_no_scale_down_below_min_workers(self):
        mgr = self._make(scale_down_idle_seconds=60, min_workers=1)
        decision = mgr.decide_scaling(
            queue_backlog=0,
            active_workers=1,
            idle_workers=1,
            longest_idle_seconds=999,
        )
        assert decision["action"] == "hold"
        assert decision["target_workers"] == 1

    def test_no_scale_up_above_max_workers(self):
        mgr = self._make(scale_up_queue_threshold=10, max_workers=3)
        decision = mgr.decide_scaling(
            queue_backlog=999,
            active_workers=3,
            idle_workers=0,
        )
        assert decision["action"] == "hold"
        assert decision["target_workers"] == 3

    def test_heartbeat_alive_and_expired(self):
        mgr = self._make(worker_heartbeat_ttl_seconds=60)
        mgr.record_heartbeat("w1")
        assert "w1" in mgr.get_alive_workers()
        assert "w1" not in mgr.get_expired_workers()

    def test_heartbeat_expires_after_ttl(self):
        mgr = self._make(worker_heartbeat_ttl_seconds=0.05)
        mgr.record_heartbeat("w2")
        time.sleep(0.1)
        assert "w2" not in mgr.get_alive_workers()
        assert "w2" in mgr.get_expired_workers()

    def test_get_config_returns_copy(self):
        mgr = self._make()
        cfg = mgr.get_config()
        cfg["min_workers"] = 999
        assert mgr.get_config()["min_workers"] != 999