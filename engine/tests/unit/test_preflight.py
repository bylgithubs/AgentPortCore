from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agentportcore.engine.planning.preflight import (
    _estimate_deviation_rate,
    _identify_critical_path,
    _simulate_resource,
    _simulate_tool_health,
    preflight_dag_validate,
)


def _cfg(**overrides):
    base = {
        "enabled": True,
        "plan_simulation": True,
        "tool_health_simulation": False,
        "resource_simulation": True,
        "critical_path_identification": True,
        "auto_correction": False,
        "max_concurrent_per_task": 10,
    }
    base.update(overrides)
    return base


def test_empty_plan_invalid():
    result = preflight_dag_validate({"tasks": []}, config=_cfg())
    assert result["valid"] is False
    assert result["reason"] == "empty_plan"


def test_valid_dag_passes():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
            {"task_id": "t3", "depends_on": ["t2"]},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg())
    assert result["valid"] is True
    assert result["has_cycle"] is False
    assert len(result["execution_waves"]) > 0


def test_dangling_dependency_detected():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": ["nonexistent"]},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(auto_correction=False))
    assert result["valid"] is False
    assert result["dangling_deps"]
    assert "t1->nonexistent" in result["dangling_deps"]


def test_circular_dependency_detected():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": ["t2"]},
            {"task_id": "t2", "depends_on": ["t1"]},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(auto_correction=False))
    assert result["valid"] is False
    assert result["has_cycle"] is True
    assert result["cycle_path"]


def test_disconnected_nodes_detected():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
            {"task_id": "t3", "depends_on": []},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg())
    assert result["valid"] is False
    assert "t3" in result["disconnected"]


def test_critical_path_identified():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
            {"task_id": "t3", "depends_on": ["t2"]},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg())
    assert result["critical_path"] == ["t1", "t2", "t3"]


def test_resource_overload_detected():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": []},
            {"task_id": "t3", "depends_on": []},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(max_concurrent_per_task=2))
    assert result["resource_overload"]


def test_preflight_disabled_returns_valid():
    result = preflight_dag_validate({"tasks": []}, config={"enabled": False})
    assert result["valid"] is True
    assert result["reason"] == "preflight_disabled"


def test_auto_correction_removes_dangling_deps():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": ["nonexistent"]},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(auto_correction=True))
    assert result["valid"] is True
    assert result["auto_corrected"] is True


def test_auto_correction_breaks_cycle():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": ["t2"]},
            {"task_id": "t2", "depends_on": ["t1"]},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(auto_correction=True))
    assert result["valid"] is True
    assert result["has_cycle"] is False


def test_auto_correction_connects_disconnected_with_root():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": ["t1"]},
            {"task_id": "t3", "depends_on": []},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(auto_correction=True))
    assert result["valid"] is True
    assert result["disconnected"] == []


def test_auto_correction_connects_disconnected_no_root():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": ["t2"]},
            {"task_id": "t2", "depends_on": ["t3"]},
            {"task_id": "t3", "depends_on": []},
            {"task_id": "t4", "depends_on": []},
        ]
    }
    result = preflight_dag_validate(plan, config=_cfg(auto_correction=True))
    assert result["valid"] is True


class TestEstimateDeviationRate:
    def test_empty_task_map(self):
        assert _estimate_deviation_rate({}, []) == 0.0

    def test_single_wave(self):
        task_map = {"t1": {}}
        waves = [["t1"]]
        assert _estimate_deviation_rate(task_map, waves) == 0.0


class TestSimulateToolHealth:
    def test_no_tools_returns_empty(self):
        assert _simulate_tool_health({"t1": {}}) == []

    def test_tools_without_redis(self):
        task_map = {"t1": {"tools": ["search"]}}
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = None
            result = _simulate_tool_health(task_map)
        assert result == []

    def test_unhealthy_tool_detected(self):
        task_map = {"t1": {"tools": ["search"]}}
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=b"false")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = fake_client
            result = _simulate_tool_health(task_map)
        assert "search" in result

    def test_healthy_tool_not_flagged(self):
        task_map = {"t1": {"tools": ["search"]}}
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=b"true")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = fake_client
            result = _simulate_tool_health(task_map)
        assert result == []

    def test_redis_get_exception_swallowed(self):
        task_map = {"t1": {"tools": ["search"]}}
        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=RuntimeError("redis down"))
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = fake_client
            result = _simulate_tool_health(task_map)
        assert result == []


class TestPreflightWithToolHealth:
    def test_tool_health_simulation_enabled(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "depends_on": [], "tools": ["search"]},
            ]
        }
        fake_client = MagicMock()
        fake_client.get = AsyncMock(return_value=b"false")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = fake_client
            result = preflight_dag_validate(plan, config=_cfg(tool_health_simulation=True))
        assert "search" in result["unhealthy_tools"]


class TestIdentifyCriticalPath:
    def test_empty_map(self):
        assert _identify_critical_path({}, {}) == []


class TestSimulateResource:
    def test_no_overload(self):
        assert _simulate_resource({}, [["t1", "t2"]], 3) == []

    def test_overload_detected(self):
        result = _simulate_resource({}, [["t1", "t2", "t3"]], 2)
        assert len(result) == 1


class TestLoadPreflightConfig:
    def test_returns_default_when_db_unavailable(self):
        import sys

        from agentportcore.engine.planning.preflight import _load_preflight_config, _preflight_config_cache

        _preflight_config_cache["value"] = None
        saved = sys.modules.pop("agentportcore.engine.config.settings", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.config.settings": None}):
                cfg = _load_preflight_config()
            assert cfg["enabled"] is True
            assert cfg["plan_simulation"] is True
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.config.settings"] = saved

    def test_loads_config_from_pg(self):
        from agentportcore.engine.planning.preflight import _load_preflight_config, _preflight_config_cache

        _preflight_config_cache["value"] = None
        fake_cur = MagicMock()
        fake_cur.__enter__.return_value = fake_cur
        fake_cur.fetchall = MagicMock(return_value=[("enabled", False), ("nested", {"a": 1})])
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock(return_value=fake_cur)
        fake_settings = MagicMock()
        fake_settings.database_url = "postgresql+asyncpg://user:pass@localhost:5432/db"

        with patch("agentportcore.engine.config.settings.get_settings", return_value=fake_settings), \
             patch("agentportcore.engine.infrastructure.postgres.connection.psycopg_connect", return_value=fake_conn):
            cfg = _load_preflight_config()
        assert cfg["enabled"] is False
        assert cfg["nested"] == {"a": 1}
        fake_conn.close.assert_called_once()

    def test_pg_connect_failure_returns_default(self):
        from agentportcore.engine.planning.preflight import _load_preflight_config, _preflight_config_cache

        _preflight_config_cache["value"] = None
        fake_settings = MagicMock()
        fake_settings.database_url = "postgresql://localhost/db"

        with patch("agentportcore.engine.config.settings.get_settings", return_value=fake_settings), \
             patch("agentportcore.engine.infrastructure.postgres.connection.psycopg_connect", side_effect=RuntimeError("conn fail")):
            cfg = _load_preflight_config()
        assert cfg["enabled"] is True
