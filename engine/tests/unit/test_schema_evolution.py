from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from agentportcore.engine.planning.schema_evolution import (
    ToolSchemaWatcher,
    _schema_hash,
    get_schema_watcher,
)


class TestSchemaHash:
    def test_hash_stable_regardless_of_key_order(self):
        s1 = {"a": 1, "b": 2}
        s2 = {"b": 2, "a": 1}
        assert _schema_hash(s1) == _schema_hash(s2)

    def test_hash_different_for_different_schemas(self):
        s1 = {"a": 1}
        s2 = {"a": 2}
        assert _schema_hash(s1) != _schema_hash(s2)

    def test_hash_handles_nested_structures(self):
        s1 = {"a": [1, 2, 3], "b": {"c": "d"}}
        s2 = {"b": {"c": "d"}, "a": [3, 2, 1]}
        assert _schema_hash(s1) == _schema_hash(s2)


class FakeTool:
    def __init__(self, tool_id: str, schema: dict):
        self.tool_id = tool_id
        self.schema = schema


class TestToolSchemaWatcher:
    def test_disabled_returns_empty(self):
        watcher = ToolSchemaWatcher(config={"enabled": False})
        assert watcher.scan_once() == []

    def test_first_scan_records_hashes_no_changes(self):
        watcher = ToolSchemaWatcher()
        tools = [FakeTool("t1", {"p1": "string"})]
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.return_value = tools
            changes = watcher.scan_once()
        assert changes == []
        assert watcher.get_stats()["monitored_tools"] == 1

    def test_second_scan_detects_change(self):
        watcher = ToolSchemaWatcher()
        tools_v1 = [FakeTool("t1", {"p1": "string"})]
        tools_v2 = [FakeTool("t1", {"p1": "integer"})]
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.return_value = tools_v1
            watcher.scan_once()
            tr.list_all.return_value = tools_v2
            changes = watcher.scan_once()
        assert len(changes) == 1
        assert changes[0]["tool_id"] == "t1"
        assert changes[0]["old_hash"] != changes[0]["new_hash"]

    def test_no_change_when_schema_unchanged(self):
        watcher = ToolSchemaWatcher()
        tools = [FakeTool("t1", {"p1": "string"})]
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.return_value = tools
            watcher.scan_once()
            changes = watcher.scan_once()
        assert changes == []

    def test_skips_tools_without_id(self):
        watcher = ToolSchemaWatcher()
        tools = [FakeTool("", {"p1": "string"})]
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.return_value = tools
            changes = watcher.scan_once()
        assert changes == []

    def test_skips_tools_without_schema(self):
        watcher = ToolSchemaWatcher()
        tool = MagicMock()
        tool.tool_id = "t1"
        tool.schema = None
        tool.parameters = None
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.return_value = [tool]
            changes = watcher.scan_once()
        assert changes == []

    def test_get_recent_changes_filters_by_time(self):
        watcher = ToolSchemaWatcher()
        old_change = {"tool_id": "t1", "changed_at": time.time() - 7200}
        new_change = {"tool_id": "t2", "changed_at": time.time()}
        watcher._changes = [old_change, new_change]
        recent = watcher.get_recent_changes(since_seconds=3600)
        assert len(recent) == 1
        assert recent[0]["tool_id"] == "t2"

    def test_get_stats_returns_correct_counts(self):
        watcher = ToolSchemaWatcher()
        watcher._schema_hashes = {"t1": "hash1", "t2": "hash2"}
        watcher._changes = [{"tool_id": "t1"}]
        stats = watcher.get_stats()
        assert stats["enabled"] is True
        assert stats["monitored_tools"] == 2
        assert stats["total_changes"] == 1

    def test_trigger_replan_import_failure_handled(self):
        watcher = ToolSchemaWatcher(config={"enabled": True, "auto_trigger_replan": True})
        tools_v1 = [FakeTool("t1", {"p1": "string"})]
        tools_v2 = [FakeTool("t1", {"p1": "integer"})]
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.return_value = tools_v1
            watcher.scan_once()
            tr.list_all.return_value = tools_v2
            changes = watcher.scan_once()
        assert len(changes) == 1

    def test_scan_returns_empty_when_registry_unavailable(self):
        watcher = ToolSchemaWatcher()
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as tr:
            tr.list_all.side_effect = RuntimeError("registry down")
            changes = watcher.scan_once()
        assert changes == []


class TestGetSchemaWatcher:
    def test_returns_singleton(self):
        w1 = get_schema_watcher()
        w2 = get_schema_watcher()
        assert w1 is w2