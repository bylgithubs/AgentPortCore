from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from agentportcore.engine.orchestrator.canary import (
    CanaryDataIsolation,
    EnhancedOrchestratorCanary,
    get_canary,
    get_canary_data_isolation,
)


class TestEnhancedOrchestratorCanary:
    def test_mode_off_returns_false(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "off", 100) is False

    def test_mode_on_returns_true(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "on", 0) is True

    def test_mode_shadow_returns_false(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "shadow", 100) is False

    def test_mode_canary_respects_percent(self):
        c = EnhancedOrchestratorCanary()
        seen_enhanced = 0
        for i in range(1000):
            if c.should_use_enhanced(f"thread-{i}", "canary", 50):
                seen_enhanced += 1
        assert 300 < seen_enhanced < 700

    def test_canary_percent_0_never_uses_enhanced(self):
        c = EnhancedOrchestratorCanary()
        for i in range(100):
            assert c.should_use_enhanced(f"t-{i}", "canary", 0) is False

    def test_canary_percent_100_always_uses_enhanced(self):
        c = EnhancedOrchestratorCanary()
        for i in range(100):
            assert c.should_use_enhanced(f"t-{i}", "canary", 100) is True

    def test_auto_rollback_on_high_error_rate(self):
        c = EnhancedOrchestratorCanary()
        for _ in range(12):
            c.record_result(False)
        assert c._is_rollback_active()
        assert c.should_use_enhanced("t1", "on", 100) is False

    def test_no_rollback_with_low_error_rate(self):
        c = EnhancedOrchestratorCanary()
        for _ in range(20):
            c.record_result(True)
        assert not c._is_rollback_active()

    def test_get_stats(self):
        c = EnhancedOrchestratorCanary()
        c.record_result(True)
        c.record_result(False)
        stats = c.get_stats()
        assert stats["total"] == 2
        assert stats["errors"] == 1
        assert stats["error_rate"] == 0.5

    def test_rollback_cooldown_expires(self):
        c = EnhancedOrchestratorCanary()
        for _ in range(12):
            c.record_result(False)
        c._rolled_back_until = time.monotonic() - 1
        assert not c._is_rollback_active()
        assert c.should_use_enhanced("t1", "on", 100) is True

    def test_get_canary_singleton(self):
        c1 = get_canary()
        c2 = get_canary()
        assert c1 is c2


class TestCanaryDataIsolation:
    def test_canary_namespace_has_prefix(self):
        di = CanaryDataIsolation(enabled=True)
        ns = di.get_namespace("thread-123", is_canary=True)
        assert ns.startswith("canary_")
        assert "thread-123" in ns

    def test_non_canary_namespace_no_prefix(self):
        di = CanaryDataIsolation(enabled=True)
        ns = di.get_namespace("thread-123", is_canary=False)
        assert not ns.startswith("canary_")
        assert ns == "thread-123"

    def test_canary_checkpoint_prefix(self):
        di = CanaryDataIsolation(enabled=True)
        assert di.get_checkpoint_prefix(is_canary=True) == "canary_"
        assert di.get_checkpoint_prefix(is_canary=False) == ""

    def test_no_production_leak_passes_when_correct(self):
        di = CanaryDataIsolation(enabled=True)
        ns = di.get_namespace("t1", is_canary=True)
        assert di.assert_no_production_leak(ns, is_canary=True) is True

    def test_no_production_leak_fails_when_leaked(self):
        di = CanaryDataIsolation(enabled=True)
        assert di.assert_no_production_leak("production-namespace", is_canary=True) is False

    def test_disabled_isolation_no_prefix(self):
        di = CanaryDataIsolation(enabled=False)
        ns = di.get_namespace("t1", is_canary=True)
        assert not ns.startswith("canary_")

    def test_get_data_isolation_singleton(self):
        d1 = get_canary_data_isolation()
        d2 = get_canary_data_isolation()
        assert d1 is d2