from __future__ import annotations

import asyncio
import hashlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.infrastructure.audit.audit_logger import AuditEntry, AuditLogger, audit_logger
from agentportcore.engine.infrastructure.audit.data_retention import (
    DEFAULT_RETENTION_POLICIES,
    data_retention_cleanup,
    start_janitor_loop,
    stop_janitor_loop,
)
from agentportcore.engine.infrastructure.audit.token_budget import (
    CostReport,
    SemanticCache,
    TokenBudget,
    TokenBudgetManager,
    token_budget_manager,
)


class TestAuditLogger:
    def setup_method(self):
        audit_logger._entries.clear()
        audit_logger._last_hash = "genesis"
        audit_logger._pg_pool = None

    def test_singleton(self):
        a1 = AuditLogger()
        a2 = AuditLogger()
        assert a1 is a2

    def test_log_creates_entry(self):
        entry = audit_logger.log(
            action="update_config",
            resource_type="config",
            resource_id="cfg-1",
            actor_id="user-1",
            before={"key": "old"},
            after={"key": "new"},
        )
        assert entry.action == "update_config"
        assert entry.actor_id == "user-1"
        assert entry.before_json == {"key": "old"}
        assert entry.after_json == {"key": "new"}
        assert entry.timestamp > 0
        assert entry.chain_hash != ""

    def test_log_security_event_flag(self):
        entry = audit_logger.log(
            action="delete_user",
            resource_type="user",
            resource_id="u-1",
            is_security_event=True,
        )
        assert entry.is_security_event is True

    def test_chain_hash_changes_between_entries(self):
        e1 = audit_logger.log("action1", "type1", "id1")
        e2 = audit_logger.log("action2", "type2", "id2")
        assert e1.chain_hash != e2.chain_hash

    def test_chain_hash_links_previous(self):
        e1 = audit_logger.log("action1", "type1", "id1")
        e2 = audit_logger.log("action2", "type2", "id2")
        expected_payload = json.dumps({
            "entry_id": e2.entry_id,
            "actor_id": e2.actor_id,
            "action": e2.action,
            "resource_type": e2.resource_type,
            "resource_id": e2.resource_id,
            "timestamp": e2.timestamp,
            "prev_hash": e1.chain_hash,
        }, sort_keys=True)
        expected_hash = hashlib.sha256(expected_payload.encode()).hexdigest()
        assert e2.chain_hash == expected_hash

    def test_entry_to_dict(self):
        entry = AuditEntry(
            entry_id="e1",
            actor_id="a1",
            action="act",
            resource_type="rt",
            resource_id="rid",
        )
        d = entry.to_dict()
        assert d["entry_id"] == "e1"
        assert d["action"] == "act"
        assert d["is_security_event"] is False

    def test_list_filters_by_actor(self):
        audit_logger.log("a1", "t1", "r1", actor_id="user-A")
        audit_logger.log("a2", "t2", "r2", actor_id="user-B")
        results = audit_logger.list(actor_id="user-A")
        assert len(results) == 1
        assert results[0].actor_id == "user-A"

    def test_list_filters_by_action(self):
        audit_logger.log("create", "t1", "r1")
        audit_logger.log("update", "t1", "r1")
        audit_logger.log("create", "t2", "r2")
        results = audit_logger.list(action="create")
        assert len(results) == 2

    def test_security_events_only(self):
        audit_logger.log("login", "user", "u1", is_security_event=True)
        audit_logger.log("view", "page", "p1", is_security_event=False)
        results = audit_logger.security_events()
        assert len(results) == 1
        assert results[0].is_security_event is True

    def test_max_entries_capped(self):
        audit_logger._max_entries = 5
        for i in range(10):
            audit_logger.log(f"action-{i}", "t", f"r-{i}")
        assert len(audit_logger._entries) == 5
        audit_logger._max_entries = 10000

    @pytest.mark.asyncio
    async def test_verify_chain_no_pool(self):
        original_pool = audit_logger._pg_pool
        audit_logger._pg_pool = None
        try:
            with patch.dict("os.environ", {}, clear=True):
                result = await audit_logger.verify_chain()
            assert result["verified"] is False
            assert result["reason"] == "no pg pool"
        finally:
            audit_logger._pg_pool = original_pool

    @pytest.mark.asyncio
    async def test_persist_to_pg_with_pool(self):
        mock_pool = MagicMock()
        mock_conn = AsyncMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
        audit_logger.set_pg_pool(mock_pool)
        entry = audit_logger.log("test", "t", "r")
        await asyncio.sleep(0.05)
        assert mock_conn.execute.called


class TestTokenBudget:
    def test_remaining(self):
        b = TokenBudget(run_id="r1", limit=1000)
        assert b.remaining() == 1000
        b.consume(300, 200)
        assert b.remaining() == 500

    def test_consume_sets_exhausted(self):
        b = TokenBudget(run_id="r1", limit=100)
        ok = b.consume(60, 50)
        assert ok is False
        assert b.is_exhausted is True
        assert b.used == 110

    def test_consume_after_exhausted_returns_false(self):
        b = TokenBudget(run_id="r1", limit=100)
        b.consume(60, 50)
        ok = b.consume(10, 10)
        assert ok is False

    def test_consume_tracks_cache_hits(self):
        b = TokenBudget(run_id="r1", limit=10000)
        b.consume(100, 50, from_cache=True)
        b.consume(100, 50, from_cache=False)
        assert b.cache_hits == 1
        assert b.cache_misses == 1


class TestTokenBudgetManager:
    def setup_method(self):
        token_budget_manager._budgets.clear()

    def test_singleton(self):
        m1 = TokenBudgetManager()
        m2 = TokenBudgetManager()
        assert m1 is m2

    def test_set_and_get_budget(self):
        b = token_budget_manager.set_budget("run-1", limit=5000)
        assert b.limit == 5000
        fetched = token_budget_manager.get_budget("run-1")
        assert fetched is b

    def test_get_nonexistent_budget(self):
        assert token_budget_manager.get_budget("nonexistent") is None

    def test_record_usage_creates_budget_if_missing(self):
        ok = token_budget_manager.record_usage("new-run", 100, 50)
        assert ok is True
        b = token_budget_manager.get_budget("new-run")
        assert b is not None
        assert b.input_tokens == 100
        assert b.output_tokens == 50

    def test_record_usage_with_model_breakdown(self):
        token_budget_manager.set_budget("run-1", limit=100000)
        token_budget_manager.record_usage("run-1", 1000, 500, model="gpt-4o")
        token_budget_manager.record_usage("run-1", 200, 100, model="gpt-4o")
        b = token_budget_manager.get_budget("run-1")
        assert b.model_breakdown["gpt-4o"]["input"] == 1200
        assert b.model_breakdown["gpt-4o"]["output"] == 600
        assert b.model_breakdown["gpt-4o"]["total"] == 1800

    def test_estimate_cost(self):
        token_budget_manager.set_budget("run-1", limit=100000)
        token_budget_manager.record_usage("run-1", 1000, 500, model="gpt-4o")
        report = token_budget_manager.estimate_cost("run-1")
        assert isinstance(report, CostReport)
        assert report.total_tokens == 1500
        assert report.estimated_cost_usd > 0

    def test_estimate_cost_nonexistent_run(self):
        report = token_budget_manager.estimate_cost("nonexistent")
        assert report.total_tokens == 0
        assert report.estimated_cost_usd == 0.0

    def test_get_total_usage(self):
        token_budget_manager.set_budget("r1", limit=100000)
        token_budget_manager.set_budget("r2", limit=100000)
        token_budget_manager.record_usage("r1", 100, 50)
        token_budget_manager.record_usage("r2", 200, 100)
        total = token_budget_manager.get_total_usage()
        assert total["input"] == 300
        assert total["output"] == 150
        assert total["total"] == 450


class TestSemanticCache:
    def test_put_and_get(self):
        c = SemanticCache()
        c.put("key1", {"value": 1})
        assert c.get("key1") == {"value": 1}

    def test_get_missing_returns_none(self):
        c = SemanticCache()
        assert c.get("missing") is None

    def test_clear(self):
        c = SemanticCache()
        c.put("k1", "v1")
        c.clear()
        assert c.get("k1") is None


class TestDataRetention:
    def test_default_policies_exist(self):
        assert "audit_logs" in DEFAULT_RETENTION_POLICIES
        assert "event_logs" in DEFAULT_RETENTION_POLICIES
        assert "tool_execution_logs" in DEFAULT_RETENTION_POLICIES

    @pytest.mark.asyncio
    async def test_cleanup_disabled_policy(self):
        policies = {
            "audit_logs": {"enabled": False, "table": "t1", "max_age_days": 30},
        }
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.rowcount = 0
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            return_value=mock_conn,
        ):
            result = await data_retention_cleanup(policies=policies)
            assert result["by_policy"]["audit_logs"] == 0

    @pytest.mark.asyncio
    async def test_cleanup_deletes_expired(self):
        policies = {
            "audit_logs": {"enabled": True, "table": "audit_logs", "max_age_days": 30},
        }
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.rowcount = 42
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            return_value=mock_conn,
        ):
            result = await data_retention_cleanup(policies=policies)
            assert result["cleaned_total"] == 42
            assert result["by_policy"]["audit_logs"] == 42

    @pytest.mark.asyncio
    async def test_cleanup_uses_max_age_seconds(self):
        policies = {
            "intermediate": {
                "enabled": True,
                "table": "intermediate_results",
                "max_age_seconds": 3600,
            },
        }
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.rowcount = 5
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            return_value=mock_conn,
        ):
            result = await data_retention_cleanup(policies=policies)
            assert result["cleaned_total"] == 5

    @pytest.mark.asyncio
    async def test_janitor_loop_start_stop(self):
        task = await start_janitor_loop(interval_seconds=3600.0)
        assert task is not None
        assert not task.done()
        await stop_janitor_loop(task)
        assert task.cancelled()