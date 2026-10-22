from __future__ import annotations

import time

import pytest
from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
    CircuitOpenError,
    RetrieverCircuitBreaker,
)


def _fail():
    raise RuntimeError("boom")


async def _ok():
    return "ok"


async def _raise():
    raise RuntimeError("boom")


class TestRetrieverCircuitBreaker:
    def test_initially_closed(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=3, recovery_timeout=0.1)
        assert cb.state == "CLOSED"

    @pytest.mark.asyncio
    async def test_opens_after_threshold(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=3, recovery_timeout=0.1)
        for _ in range(3):
            with pytest.raises(RuntimeError):
                await cb.call(_raise)
        assert cb.state == "OPEN"

    @pytest.mark.asyncio
    async def test_raises_when_open(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=1, recovery_timeout=10.0)
        with pytest.raises(RuntimeError):
            await cb.call(_raise)
        with pytest.raises(CircuitOpenError):
            await cb.call(_ok)

    @pytest.mark.asyncio
    async def test_half_open_after_recovery(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=1, recovery_timeout=0.05)
        with pytest.raises(RuntimeError):
            await cb.call(_raise)
        assert cb.state == "OPEN"
        time.sleep(0.06)
        assert cb.state == "HALF_OPEN"

    @pytest.mark.asyncio
    async def test_closes_after_success_in_half_open(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=1, recovery_timeout=0.05)
        with pytest.raises(RuntimeError):
            await cb.call(_raise)
        time.sleep(0.06)
        for _ in range(3):
            result = await cb.call(_ok)
            assert result == "ok"
        assert cb.state == "CLOSED"

    @pytest.mark.asyncio
    async def test_failure_in_half_open_reopens(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=5, recovery_timeout=0.05)
        for _ in range(5):
            with pytest.raises(RuntimeError):
                await cb.call(_raise)
        assert cb.state == "OPEN"
        time.sleep(0.06)
        assert cb.state == "HALF_OPEN"
        with pytest.raises(RuntimeError):
            await cb.call(_raise)
        assert cb.state == "OPEN"

    @pytest.mark.asyncio
    async def test_success_does_not_count_as_failure(self):
        cb = RetrieverCircuitBreaker("test", failure_threshold=3, recovery_timeout=10.0)
        for _ in range(5):
            result = await cb.call(_ok)
            assert result == "ok"
        assert cb.state == "CLOSED"

    @pytest.mark.asyncio
    async def test_multiple_circuits_independent(self):
        cb1 = RetrieverCircuitBreaker("dense", failure_threshold=1, recovery_timeout=10.0)
        cb2 = RetrieverCircuitBreaker("sparse", failure_threshold=1, recovery_timeout=10.0)
        with pytest.raises(RuntimeError):
            await cb1.call(_raise)
        assert cb1.state == "OPEN"
        assert cb2.state == "CLOSED"