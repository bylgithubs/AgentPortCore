from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from agentportcore.engine.infrastructure.observability.slo_tracker import (
    SLO_DEFINITIONS,
    SloTracker,
)


def test_slo_definitions_complete():
    expected = {
        "l1_success_rate", "l2_success_rate", "l3_success_rate",
        "l1_p95_latency", "l2_p95_latency", "l3_p95_latency",
        "replan_convergence_rate", "oscillation_rate", "config_hot_apply_latency",
    }
    assert set(SLO_DEFINITIONS.keys()) == expected


def test_record_success_and_evaluate():
    tracker = SloTracker(window_seconds=300)
    for _ in range(100):
        tracker.record_success("l1", True)

    result = tracker.evaluate("l1_success_rate")
    assert result["compliant"] is True
    assert result["sample_count"] == 100
    assert result["measured"] == 1.0


def test_l1_success_rate_breach():
    tracker = SloTracker(window_seconds=300)
    for _ in range(10):
        tracker.record_success("l1", False)

    result = tracker.evaluate("l1_success_rate")
    assert result["compliant"] is False
    assert result["measured"] == 0.0


def test_latency_p95_breach():
    tracker = SloTracker(window_seconds=300)
    for _ in range(20):
        tracker.record_latency("l1", 15.0)

    result = tracker.evaluate("l1_p95_latency")
    assert result["compliant"] is False
    assert result["measured"] >= 10.0


def test_latency_p95_compliant():
    tracker = SloTracker(window_seconds=300)
    for _ in range(20):
        tracker.record_latency("l1", 5.0)

    result = tracker.evaluate("l1_p95_latency")
    assert result["compliant"] is True
    assert result["measured"] <= 10.0


def test_replan_convergence():
    tracker = SloTracker(window_seconds=300)
    for _ in range(90):
        tracker.record_replan_outcome(True)
    for _ in range(10):
        tracker.record_replan_outcome(False)

    result = tracker.evaluate("replan_convergence_rate")
    assert result["compliant"] is True
    assert result["measured"] == 0.9


def test_oscillation_rate():
    tracker = SloTracker(window_seconds=300)
    for _ in range(97):
        tracker.record_oscillation(1)
    for _ in range(3):
        tracker.record_oscillation(5)

    result = tracker.evaluate("oscillation_rate")
    assert result["compliant"] is True
    assert result["measured"] == 0.03


def test_oscillation_breach():
    tracker = SloTracker(window_seconds=300)
    for _ in range(50):
        tracker.record_oscillation(5)

    result = tracker.evaluate("oscillation_rate")
    assert result["compliant"] is False
    assert result["measured"] == 1.0


def test_config_hot_apply_latency():
    tracker = SloTracker(window_seconds=300)
    for _ in range(10):
        tracker.record_config_hot_apply(1.0)

    result = tracker.evaluate("config_hot_apply_latency")
    assert result["compliant"] is True


def test_insufficient_data():
    tracker = SloTracker(window_seconds=300)
    result = tracker.evaluate("l1_success_rate")
    assert result["status"] == "insufficient_data"
    assert result["compliant"] is True


def test_window_pruning():
    tracker = SloTracker(window_seconds=1)
    tracker.record_success("l1", True)
    time.sleep(1.1)
    tracker.record_success("l1", False)

    result = tracker.evaluate("l1_success_rate")
    assert result["sample_count"] == 1
    assert result["measured"] == 0.0


def test_check_and_alert_triggers_breach():
    tracker = SloTracker(window_seconds=300)
    for _ in range(10):
        tracker.record_success("l1", False)

    with patch(
        "agentportcore.engine.infrastructure.observability.slo_tracker.check_slo_breach_alert"
    ) as mock_alert:
        breaches = tracker.check_and_alert()
        assert len(breaches) >= 1
        assert mock_alert.called
        assert tracker.get_consecutive_breaches()["l1_success_rate"] == 1


def test_consecutive_breaches_reset_on_compliance():
    tracker = SloTracker(window_seconds=300)
    for _ in range(10):
        tracker.record_success("l1", False)
    tracker.check_and_alert()
    assert tracker.get_consecutive_breaches()["l1_success_rate"] == 1

    tracker._samples["l1_success_rate"].clear()
    for _ in range(100):
        tracker.record_success("l1", True)
    tracker.check_and_alert()
    assert tracker.get_consecutive_breaches()["l1_success_rate"] == 0


def test_breach_history_recorded():
    tracker = SloTracker(window_seconds=300)
    for _ in range(10):
        tracker.record_success("l1", False)
    tracker.check_and_alert()

    history = tracker.get_breach_history("l1_success_rate")
    assert len(history) == 1
    assert history[0]["name"] == "l1_success_rate"
    assert "measured" in history[0]
    assert "target" in history[0]


def test_rollback_after_consecutive_breaches():
    tracker = SloTracker(
        window_seconds=300,
        consecutive_breaches_for_rollback=3,
    )
    for _ in range(10):
        tracker.record_success("l1", False)

    with patch(
        "agentportcore.engine.infrastructure.observability.slo_tracker.fire_and_forget_alert"
    ), patch(
        "agentportcore.engine.config_loader.config_rollback.auto_rollback_on_slo_breach"
    ) as mock_rollback:
        tracker.check_and_alert()
        tracker.check_and_alert()
        tracker.check_and_alert()
        assert mock_rollback.called


def test_evaluate_all():
    tracker = SloTracker(window_seconds=300)
    tracker.record_success("l1", True)
    tracker.record_latency("l1", 1.0)

    results = tracker.evaluate_all()
    assert "l1_success_rate" in results
    assert "l1_p95_latency" in results
    assert "replan_convergence_rate" in results
    assert "oscillation_rate" in results
    assert "config_hot_apply_latency" in results


def test_unknown_slo_evaluate():
    tracker = SloTracker(window_seconds=300)
    result = tracker.evaluate("nonexistent")
    assert result["status"] == "unknown"
    assert result["compliant"] is False