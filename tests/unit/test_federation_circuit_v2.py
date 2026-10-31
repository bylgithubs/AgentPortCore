"""Phase 14: FederationCircuitBreakerV2 单元测试.

关键:
  record_failure / record_success (async) — 只有达到 threshold 才变 OPEN
  all_states() 只在熔断激活后才有内容
  instance() 单例
  FederationCircuitBreakerV2 是 classmethod instance, 不是 dataclass
"""
from __future__ import annotations

import asyncio

import pytest

from agentportcore.engine.domain.entities.federation import (
    FederationHealthResult,
    FederationRouteDecision,
    RemoteExecutionSnapshot,
)
from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import (
    FederationCircuitBreakerV2,
)


class TestFederationEntities:
    def test_remote_execution_snapshot_defaults(self):
        s = RemoteExecutionSnapshot(engine_id="e1")
        assert s.run_ids == []
        assert s.running_node_ids == []
        assert s.checkpoint_ts is None

    def test_health_result_defaults(self):
        h = FederationHealthResult(engine_id="e2")
        assert h.latency_ms == 0.0
        assert h.reachable is True

    def test_route_decision_defaults(self):
        d = FederationRouteDecision()
        assert d.local_agent_slug is None
        assert d.circuit_triggered is False


@pytest.fixture()
def breaker() -> FederationCircuitBreakerV2:
    return FederationCircuitBreakerV2()


class TestCircuitBreakerStateMachine:
    def test_initial_state_closed(self, breaker):
        assert breaker.get_state("engine-a", "agent-x") == "CLOSED"
        assert breaker.is_open("engine-a", "agent-x") is False

    @pytest.mark.asyncio
    async def test_record_failure_doesnt_immediately_open(self, breaker):
        await breaker.record_failure("engine-a", "agent-x", error="timeout")
        state = breaker.get_state("engine-a", "agent-x")
        assert state == "CLOSED"

    @pytest.mark.asyncio
    async def test_record_success_resets_failure_count(self, breaker):
        await breaker.record_failure("engine-b", "agent-y")
        await breaker.record_success("engine-b", "agent-y")
        state = breaker.get_state("engine-b", "agent-y")
        assert state == "CLOSED"

    @pytest.mark.asyncio
    async def test_record_failure_opens_after_threshold(self, breaker):
        for _ in range(10):
            await breaker.record_failure("engine-c", "agent-z")
        assert breaker.get_state("engine-c", "agent-z") != "CLOSED"
        assert breaker.is_open("engine-c", "agent-z") is True

    @pytest.mark.asyncio
    async def test_agent_granularity(self, breaker):
        await breaker.record_failure("engine-d", "agent-p")
        await breaker.record_failure("engine-d", "agent-q")
        p_state = breaker.get_state("engine-d", "agent-p")
        q_state = breaker.get_state("engine-d", "agent-q")
        assert p_state == q_state

    @pytest.mark.asyncio
    async def test_all_states_nonempty_after_failure(self, breaker):
        await breaker.record_failure("engine-e", "agent-s")
        all_s = breaker.all_states()
        assert any("engine-e" in k for k in all_s)

    def test_no_agent_slug_defaults_to_engine_level(self, breaker):
        state_with = breaker.get_state("engine-f", None)
        state_specific = breaker.get_state("engine-f", "agent-1")
        assert state_with == state_specific

    def test_instance_singleton(self):
        b1 = FederationCircuitBreakerV2.instance()
        b2 = FederationCircuitBreakerV2.instance()
        assert b1 is b2