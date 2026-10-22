"""CircuitBreaker Redis + 内存 fallback E2E — 真实 redis://localhost:6379 部署验证。"""

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest
from agentportcore.engine.domain.dynamic.services.circuit_breaker_store import (
    CircuitBreakerStateStore,
    get_circuit_breaker_store,
)

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "engine" / "src"))

REDIS_URL = os.environ.get("CB_REDIS_URL", "redis://localhost:6379/1")


def _redis_available() -> bool:
    try:
        import redis

        r = redis.Redis.from_url(REDIS_URL, decode_responses=True)
        r.ping()
        return True
    except Exception:
        return False


redis_skip = pytest.mark.skipif(not _redis_available(), reason="Redis not available")


# ═══════════════════════════════════════════════════════════
# CircuitBreakerStateStore — Redis 真实持久化
# ═══════════════════════════════════════════════════════════


class TestCircuitBreakerStateStoreRedis:
    @pytest.fixture(autouse=True)
    def _cleanup(self):

        self.store = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")
        self.store.reset("l1")
        self.store.reset("l2")
        yield
        self.store.reset("l1")
        self.store.reset("l2")

    @redis_skip
    def test_is_redis_available(self):
        assert self.store.is_redis_available is True

    def test_memory_fallback(self):

        mem = CircuitBreakerStateStore(redis_url=None, prefix="test-mem")
        assert mem.is_redis_available is False
        mem.inc_failures("x")
        assert mem.get_failures("x") == 1

    @redis_skip
    def test_failures_persist_across_instances(self):

        self.store.inc_failures("l1")
        self.store.inc_failures("l1")

        store2 = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")
        assert store2.get_failures("l1") == 2

    @redis_skip
    def test_open_until_persist(self):
        ts = time.time() + 100
        self.store.set_open_until("l1", ts)

        store2 = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")
        assert store2.get_open_until("l1") == pytest.approx(ts, abs=0.01)

    @redis_skip
    def test_probes_open_persist(self):
        self.store.set_probes_open("l1", True)

        store2 = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")
        assert store2.get_probes_open("l1") is True

    @redis_skip
    def test_reset_clears_redis(self):
        self.store.inc_failures("l1")
        self.store.set_open_until("l1", 999999.0)
        self.store.set_probes_open("l1", True)
        self.store.reset("l1")

        store2 = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")
        assert store2.get_failures("l1") == 0
        assert store2.get_open_until("l1") == 0.0
        assert store2.get_probes_open("l1") is False

    @redis_skip
    def test_snapshot_returns_redis_backend(self):
        snap = self.store.get_snapshot("l1")
        assert snap["backend"] == "redis"

    def test_snapshot_returns_memory_backend(self):

        mem = CircuitBreakerStateStore(redis_url=None, prefix="test-mem")
        snap = mem.get_snapshot("l1")
        assert snap["backend"] == "memory"

    @redis_skip
    def test_distributed_counter_two_clients(self):

        a = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")
        b = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="test-cb")

        for _ in range(5):
            a.inc_failures("l2")
        for _ in range(3):
            b.inc_failures("l2")

        assert a.get_failures("l2") == 8
        assert b.get_failures("l2") == 8


# ═══════════════════════════════════════════════════════════
# RetrieverCircuitBreaker — 熔断 → 半开 → 恢复全链路
# ═══════════════════════════════════════════════════════════


@pytest.fixture(autouse=True)
def _reset_retriever_cbs():
    from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import reset_all_circuits

    reset_all_circuits()
    yield
    reset_all_circuits()


class TestRetrieverCircuitBreakerLifecycle:
    @pytest.mark.asyncio
    async def test_closed_normal_flow(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import get_circuit_breaker

        cb = get_circuit_breaker("unit", failure_threshold=3, recovery_timeout=0.5)
        result = await cb.call(lambda: _ok("hi"))
        assert result == "hi"
        assert cb.state.value == "CLOSED"

    @pytest.mark.asyncio
    async def test_opens_after_threshold(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitOpenError,
            get_circuit_breaker,
        )

        cb = get_circuit_breaker("open-test", failure_threshold=3, recovery_timeout=60.0)

        for _ in range(3):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        assert cb.state.value == "OPEN"
        with pytest.raises(CircuitOpenError):
            await cb.call(lambda: _ok("still running"))

    @pytest.mark.asyncio
    async def test_half_open_after_recovery_timeout(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import get_circuit_breaker

        cb = get_circuit_breaker("half-test", failure_threshold=2, recovery_timeout=0.1)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        assert cb.state.value == "OPEN"
        time.sleep(0.15)
        assert cb.state.value == "HALF_OPEN"

    @pytest.mark.asyncio
    async def test_recovers_after_half_open_success(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import get_circuit_breaker

        cb = get_circuit_breaker("recover-test", failure_threshold=2, recovery_timeout=0.1)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        time.sleep(0.15)
        assert cb.state.value == "HALF_OPEN"

        result = None
        for _ in range(3):
            result = await cb.call(lambda: _ok("up"))
        assert result == "up"
        assert cb.state.value == "CLOSED"

    @pytest.mark.asyncio
    async def test_half_open_recovers_on_success(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import get_circuit_breaker

        cb = get_circuit_breaker("half-recover", failure_threshold=2, recovery_timeout=0.1, half_open_max_calls=5)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        time.sleep(0.15)
        assert cb.state.value == "HALF_OPEN"

        for _ in range(3):
            await cb.call(lambda: _ok("probe success"))
        assert cb.state.value == "CLOSED"

    @pytest.mark.asyncio
    async def test_half_open_second_call_fails_if_limit_one(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitOpenError,
            get_circuit_breaker,
        )

        cb = get_circuit_breaker("half-one", failure_threshold=2, recovery_timeout=0.1, half_open_max_calls=1)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        time.sleep(0.15)
        assert cb.state.value == "HALF_OPEN"

        with pytest.raises(RuntimeError):
            await cb.call(lambda: _boom("probe fail"))
        assert cb.state.value == "OPEN"

    @pytest.mark.asyncio
    async def test_half_open_failure_reopens(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import get_circuit_breaker

        cb = get_circuit_breaker("half-reopen", failure_threshold=2, recovery_timeout=0.1, half_open_max_calls=3)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        time.sleep(0.15)
        with pytest.raises(RuntimeError):
            await cb.call(lambda: _boom("still down"))

        assert cb.state.value == "OPEN"


async def _ok(val):
    return val


async def _boom(msg):
    raise RuntimeError(msg)


# ═══════════════════════════════════════════════════════════
# RetrieverCircuitBreaker — Redis 分布式状态同步
# ═══════════════════════════════════════════════════════════


@pytest.fixture()
def shared_store():
    from agentportcore.engine.domain.dynamic.services.circuit_breaker_store import CircuitBreakerStateStore

    store = CircuitBreakerStateStore(redis_url=REDIS_URL, prefix="dist-cb")
    store.reset("shared-stage")
    yield store
    store.reset("shared-stage")


class TestRetrieverCircuitBreakerDistributed:
    @pytest.mark.asyncio
    @redis_skip
    async def test_two_instances_share_failure_count(self, shared_store):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitState,
            get_circuit_breaker,
            reset_all_circuits,
        )

        reset_all_circuits()

        cb_a = get_circuit_breaker("shared-stage", failure_threshold=3, recovery_timeout=60, redis_url=REDIS_URL)
        cb_b = get_circuit_breaker("shared-stage", failure_threshold=3, recovery_timeout=60, redis_url=REDIS_URL)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb_a.call(lambda: _boom("down"))

        assert cb_b.state == CircuitState.CLOSED

        with pytest.raises(RuntimeError):
            await cb_a.call(lambda: _boom("down"))

        assert cb_a.state == CircuitState.OPEN
        assert cb_b.state == CircuitState.OPEN

    @pytest.mark.asyncio
    @redis_skip
    async def test_distributed_open_blocks_other_instances(self, shared_store):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitOpenError,
            CircuitState,
            get_circuit_breaker,
            reset_all_circuits,
        )

        reset_all_circuits()

        cb_a = get_circuit_breaker("shared-block", failure_threshold=2, recovery_timeout=60, redis_url=REDIS_URL)
        cb_b = get_circuit_breaker("shared-block", failure_threshold=2, recovery_timeout=60, redis_url=REDIS_URL)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb_a.call(lambda: _boom("down"))

        with pytest.raises(CircuitOpenError):
            await cb_b.call(lambda: _ok("running"))

    @pytest.mark.asyncio
    @redis_skip
    async def test_distributed_recovery_after_timeout(self, shared_store):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitState,
            get_circuit_breaker,
            reset_all_circuits,
        )

        reset_all_circuits()

        cb_a = get_circuit_breaker("shared-recover", failure_threshold=2, recovery_timeout=0.2, redis_url=REDIS_URL)
        cb_b = get_circuit_breaker("shared-recover", failure_threshold=2, recovery_timeout=0.2, redis_url=REDIS_URL)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb_a.call(lambda: _boom("down"))

        assert cb_a.state == CircuitState.OPEN
        assert cb_b.state == CircuitState.OPEN

        time.sleep(0.3)
        assert cb_a.state == CircuitState.HALF_OPEN
        assert cb_b.state == CircuitState.HALF_OPEN

        for _ in range(3):
            await cb_a.call(lambda: _ok("up again"))
        assert cb_a.state == CircuitState.CLOSED

        cb_b_fresh = get_circuit_breaker(
            "shared-recover", failure_threshold=2, recovery_timeout=0.2, redis_url=REDIS_URL
        )
        assert cb_b_fresh.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    @redis_skip
    async def test_distributed_reset_via_store(self, shared_store):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitState,
            get_circuit_breaker,
            reset_all_circuits,
        )

        reset_all_circuits()

        cb_a = get_circuit_breaker("shared-reset", failure_threshold=2, recovery_timeout=60, redis_url=REDIS_URL)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb_a.call(lambda: _boom("down"))

        assert cb_a.state == CircuitState.OPEN

        shared_store.reset("shared-reset")
        shared_store.set_state("shared-reset", CircuitState.CLOSED.value)
        reset_all_circuits()

        cb_b = get_circuit_breaker("shared-reset", failure_threshold=2, recovery_timeout=60, redis_url=REDIS_URL)
        assert cb_b.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    @redis_skip
    async def test_factory_upgrade_to_distributed_mode(self):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitState,
            get_circuit_breaker,
            reset_all_circuits,
        )

        reset_all_circuits()

        cb_mem = get_circuit_breaker("upgrade-test", failure_threshold=2, recovery_timeout=60)
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb_mem.call(lambda: _boom("down"))
        assert cb_mem.state == CircuitState.OPEN

        cb_dist = get_circuit_breaker("upgrade-test", failure_threshold=2, recovery_timeout=60, redis_url=REDIS_URL)
        assert cb_dist._store is not None
        assert cb_dist.state == CircuitState.OPEN


# ═══════════════════════════════════════════════════════════
# CircuitBreakerAutoProbe — 自动探测 + 恢复全链路
# ═══════════════════════════════════════════════════════════


async def _stable_probe():
    return "ok"


async def _failing_probe():
    raise RuntimeError("still down")


@pytest.fixture()
def _reset_autoprobe():
    from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
        CircuitBreakerAutoProbe,
        reset_all_circuits,
    )

    probe = CircuitBreakerAutoProbe.get()
    probe.cancel_all()
    probe._registry.clear()
    reset_all_circuits()
    yield
    probe.cancel_all()
    probe._registry.clear()
    reset_all_circuits()


class TestCircuitBreakerAutoProbe:
    @pytest.mark.asyncio
    async def test_auto_probe_recovers_closed(self, _reset_autoprobe):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitBreakerAutoProbe,
            CircuitState,
            get_circuit_breaker,
        )

        probe_scheduler = CircuitBreakerAutoProbe.get()
        cb = get_circuit_breaker("auto-1", failure_threshold=2, recovery_timeout=0.1)
        probe_scheduler.register(cb, _stable_probe)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        assert cb.state == CircuitState.OPEN

        await asyncio.sleep(0.4)
        assert cb.state == CircuitState.CLOSED

        probe_scheduler.unregister(cb.name)

    @pytest.mark.asyncio
    async def test_auto_probe_keeps_open_on_failure(self, _reset_autoprobe):
        from agentportcore.engine.infrastructure.knowledge.retrieval.circuit_breaker import (
            CircuitBreakerAutoProbe,
            CircuitState,
            get_circuit_breaker,
        )

        probe_scheduler = CircuitBreakerAutoProbe.get()
        cb = get_circuit_breaker("auto-2", failure_threshold=2, recovery_timeout=0.1)
        probe_scheduler.register(cb, _failing_probe)

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await cb.call(lambda: _boom("down"))

        assert cb.state == CircuitState.OPEN

        await asyncio.sleep(0.3)
        assert cb.state == CircuitState.OPEN
        probe_scheduler.unregister(cb.name)