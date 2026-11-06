from __future__ import annotations

import asyncio

import pytest

from agentportcore.engine.planning.quality_gate import (
    quality_gate_check,
    _QUALITY_GATE_DEFAULTS,
)
from agentportcore.engine.planning.failure_prediction import (
    FailurePredictor,
)
from agentportcore.engine.infrastructure.postgres.distributed_lock import (
    DeadlockDetector,
    SplitBrainProtector,
)
from agentportcore.engine.infrastructure.observability.alert_service import (
    ErrorCategory,
    RootCauseAnalyzer,
    classify_error,
    get_root_cause_analyzer,
)
from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
    TENANT_SCHEMA_PREFIX,
    get_tenant_schema,
)


class TestQualityGate:
    def test_passed_basic(self):
        state = {
            "plan": {"tasks": [{"task_id": "t1", "description": "do something"}]},
            "task_results": {"t1": "done"},
            "final_answer": "task completed successfully",
        }
        passed, reasons = quality_gate_check(state)
        assert passed is True
        assert reasons == []

    def test_completeness_fail_missing_dep_results(self):
        state = {
            "plan": {
                "tasks": [
                    {"task_id": "t1"},
                    {"task_id": "t2", "depends_on": ["t1"]},
                ]
            },
            "task_results": {},
            "final_answer": "some answer",
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False
        assert any("completeness" in r for r in reasons)

    def test_task_count_out_of_range(self):
        state = {"plan": {"tasks": []}}
        passed, reasons = quality_gate_check(state)
        assert passed is False
        assert any("task_count" in r for r in reasons)

    def test_resource_conflicts_detected(self):
        state = {
            "plan": {"tasks": [{"task_id": "t1"}]},
            "task_results": {"t1": "done"},
            "resource_conflicts": ["conflict1"],
            "final_answer": "ok",
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False
        assert any("资源冲突" in r for r in reasons)

    def test_error_rate_exceeded(self):
        state = {
            "plan": {"tasks": [{"task_id": "t1"}, {"task_id": "t2"}]},
            "task_results": {"t1": "[ERROR] failed", "t2": "[ERROR] failed"},
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False
        assert any("错误率" in r for r in reasons)

    def test_iteration_limit(self):
        state = {
            "plan": {"tasks": [{"task_id": "t1"}]},
            "task_results": {"t1": "done"},
            "iteration": 10,
            "final_answer": "ok",
        }
        passed, reasons = quality_gate_check(state, max_iterations=5)
        assert passed is False
        assert any("迭代次数" in r for r in reasons)

    def test_safety_fail(self):
        state = {
            "plan": {"tasks": [{"task_id": "t1"}]},
            "task_results": {"t1": "done"},
            "final_answer": "drop table users; rm -rf /",
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False
        assert any("safety" in r for r in reasons)


class TestFailurePrediction:
    def test_assess_risk_no_signals(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = predictor.assess_risk()
        assert result["risk_score"] == 0.0
        assert result["high_risk"] is False

    def test_assess_risk_high_dependency(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = predictor.assess_risk(dependency_status="down")
        assert result["high_risk"] is True
        assert result["preemptive_action"] == "pre_use_cached_or_degrade"

    def test_assess_risk_disabled(self):
        predictor = FailurePredictor(config={"enabled": False})
        result = predictor.assess_risk(dependency_status="down")
        assert result["high_risk"] is False

    @pytest.mark.asyncio
    async def test_preemptive_switch_tool(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.execute_preemptive_action(
            "pre_switch_alternate_tool",
            tool_name="tool_a",
            context={"alternate_tools": ["tool_b", "tool_c"]},
        )
        assert result["executed"] is True
        assert result["fallback"] == "tool_b"

    @pytest.mark.asyncio
    async def test_preemptive_no_alternate(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.execute_preemptive_action(
            "pre_switch_alternate_tool", tool_name="tool_a", context={}
        )
        assert result["executed"] is False

    @pytest.mark.asyncio
    async def test_preemptive_reassign(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.execute_preemptive_action(
            "pre_reassign_to_least_loaded",
            agent_slug="agent_a",
            context={"agent_loads": {"agent_a": 10, "agent_b": 2, "agent_c": 5}},
        )
        assert result["executed"] is True
        assert result["fallback"] == "agent_b"

    @pytest.mark.asyncio
    async def test_preemptive_validate_upstream(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.execute_preemptive_action(
            "pre_validate_upstream", context={"upstream_data": "valid_data"}
        )
        assert result["executed"] is True
        assert result["fallback"] is True

    @pytest.mark.asyncio
    async def test_preemptive_cached_or_degrade(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.execute_preemptive_action(
            "pre_use_cached_or_degrade", context={"cached_result": "cached"}
        )
        assert result["executed"] is True
        assert result["fallback"] == "cached"

    @pytest.mark.asyncio
    async def test_preemptive_degrade_no_cache(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.execute_preemptive_action(
            "pre_use_cached_or_degrade", context={}
        )
        assert result["executed"] is True
        assert result["fallback"] == "basic"

    @pytest.mark.asyncio
    async def test_assess_and_preempt_high_risk(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.assess_and_preempt(
            dependency_status="down",
            context={"cached_result": "cached_value"},
        )
        assert result["risk"]["high_risk"] is True
        assert result["preemptive"] is not None
        assert result["preemptive"]["executed"] is True

    @pytest.mark.asyncio
    async def test_assess_and_preempt_low_risk(self):
        predictor = FailurePredictor(config={"enabled": True})
        result = await predictor.assess_and_preempt(dependency_status="healthy")
        assert result["risk"]["high_risk"] is False
        assert result["preemptive"] is None


class TestSplitBrainProtector:
    def test_acquire_and_release(self):
        protector = SplitBrainProtector()
        acquired, token = protector.acquire("key1")
        assert acquired is True
        assert token
        assert protector.is_held("key1", token) is True
        assert protector.release("key1", token) is True

    def test_reject_wrong_token(self):
        protector = SplitBrainProtector()
        _, token = protector.acquire("key1")
        assert protector.release("key1", "wrong_token") is False
        assert protector.is_held("key1", token) is True

    def test_expired_lock_overridable(self):
        protector = SplitBrainProtector(max_lock_age_seconds=0)
        acquired1, _ = protector.acquire("key1")
        assert acquired1 is True
        acquired2, _ = protector.acquire("key1")
        assert acquired2 is True

    def test_renew(self):
        protector = SplitBrainProtector()
        _, token = protector.acquire("key1")
        assert protector.renew("key1", token) is True
        assert protector.renew("key1", "wrong") is False


class TestDeadlockDetector:
    def test_no_deadlock_when_acquired(self):
        detector = DeadlockDetector()
        detector.on_lock_acquire_start("lock1")
        result = detector.on_lock_acquire_end("lock1", acquired=True)
        assert result["deadlock"] is False
        assert result["retry"] is False

    def test_deadlock_after_max_retries(self):
        detector = DeadlockDetector(lock_timeout_seconds=0, max_retry_attempts=2)
        for _ in range(2):
            detector.on_lock_acquire_start("lock1")
            result = detector.on_lock_acquire_end("lock1", acquired=False)
        assert result["deadlock"] is True
        assert result["fallback_serial"] is True

    def test_retry_before_max(self):
        detector = DeadlockDetector(lock_timeout_seconds=0, max_retry_attempts=3)
        detector.on_lock_acquire_start("lock1")
        result = detector.on_lock_acquire_end("lock1", acquired=False)
        assert result["retry"] is True
        assert result["deadlock"] is False


class TestRootCauseAnalyzer:
    def test_classify_tool_failure(self):
        cat = classify_error("tool_timeout when calling search", "ToolTimeoutError")
        assert cat == ErrorCategory.TOOL_FAILURE

    def test_classify_external_dependency(self):
        cat = classify_error("connection_error postgres unavailable", "ConnectionError")
        assert cat == ErrorCategory.EXTERNAL_DEPENDENCY

    def test_classify_data_error(self):
        cat = classify_error("json_decode failed schema_error", "ValueError")
        assert cat == ErrorCategory.DATA_ERROR

    def test_analyze_produces_result(self):
        analyzer = RootCauseAnalyzer()
        result = analyzer.analyze(
            error_message="tool_timeout when calling web_search",
            error_type="ToolTimeout",
            checkpoint_id="cp_123",
            trace_id="trace_456",
        )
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

    def test_singleton(self):
        a1 = get_root_cause_analyzer()
        a2 = get_root_cause_analyzer()
        assert a1 is a2


class TestTenantSchema:
    def test_schema_prefix(self):
        assert TENANT_SCHEMA_PREFIX == "tenant_"

    def test_get_tenant_schema(self):
        schema = get_tenant_schema("t123")
        assert schema == "tenant_t123"