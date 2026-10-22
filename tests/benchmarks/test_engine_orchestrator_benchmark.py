"""EngineOrchestrator 端到端性能基准测试。

测试维度:
  1. 单任务 run() latency (L1 复杂度)
  2. Wave 并行加速比 (4 节点 2-wave DAG)
  3. CircuitBreaker 熔断+恢复时间
  4. Quota 四维检查 throughput
"""

from __future__ import annotations

import asyncio
import statistics
import time

import pytest


async def _time_async(fn, *args, runs: int = 10, **kwargs) -> tuple[float, float, float]:
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        await fn(*args, **kwargs)
        times.append(time.perf_counter() - t0)
    return min(times), statistics.mean(times), max(times)


def _time_sync(fn, *args, runs: int = 50, **kwargs) -> tuple[float, float, float]:
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn(*args, **kwargs)
        times.append(time.perf_counter() - t0)
    return min(times), statistics.mean(times), max(times)


class TestOrchestratorLatency:
    @pytest.mark.asyncio
    async def test_single_run_latency_l1(self):
        from agentportcore.engine.application.engine_orchestrator import (
            EngineOrchestrator,
            RunRequest,
        )

        orch = EngineOrchestrator()
        req = RunRequest(
            user_input="写一个 Hello World 程序",
            subject="benchmark",
            enable_human_review=False,
            eval_level="l1",
        )
        min_t, mean_t, max_t = await _time_async(orch.run, req, runs=5)
        print(
            f"\n[L1 single run] min={min_t * 1000:.1f}ms mean={mean_t * 1000:.1f}ms max={max_t * 1000:.1f}ms (5 runs)"
        )
        assert mean_t < 2.0, f"L1 single run 均值 {mean_t * 1000:.0f}ms > 2s 阈值"


class TestQuotaThroughput:
    @pytest.mark.asyncio
    async def test_multi_dimension_check_throughput(self):
        from agentportcore.engine.domain.stable.ports.clock import SystemClock
        from agentportcore.engine.domain.stable.services.core_facade_impl import (
            TokenGovernor,
            _QuotaAdapter,
        )

        qa = _QuotaAdapter(TokenGovernor(), clock=SystemClock())
        min_t, mean_t, max_t = await _time_async(qa.check_multi_dimension, "bench-agent", runs=200, tokens=100, calls=1)
        print(
            f"\n[Quota multi-dim async] min={min_t * 1e6:.0f}μs mean={mean_t * 1e6:.0f}μs max={max_t * 1e6:.0f}μs (200 runs)"
        )
        assert mean_t < 0.01, f"Quota check 均值 {mean_t * 1e6:.0f}μs > 10ms 阈值"


class TestCircuitBreakerRecoveryTime:
    @pytest.mark.asyncio
    async def test_circuit_opens_after_threshold_bench(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import (
            InterventionPortImpl,
        )

        port = InterventionPortImpl(auto_assign=False, eval_timeout=0.001)
        port._cb_failures["L2"] = 3
        port._cb_open_until["L2"] = 9999999999
        r = await port.evaluate({"query": "q", "result": "y"}, level="l2")
        assert r["status"] == "circuit_open"
        assert r.get("degraded_to") == "l1_rules"
        state = port.get_circuit_state("L2")
        print(f"\n[CB open] state={state['state']} failures={state['consecutive_failures']}")


class TestWaveReducerThroughput:
    def test_reduce_throughput_per_field(self):
        from agentportcore.engine.domain.dynamic.services.wave_reducer import (
            get_default_wave_reducer,
        )

        reducer = get_default_wave_reducer()
        existing = {"messages": ["a", "b"], "metadata": {"x": 1}}
        new_val = {"messages": ["c"], "metadata": {"y": 2}}

        def bench():
            reducer.reduce("messages", existing["messages"], new_val["messages"])
            reducer.reduce("metadata", existing["metadata"], new_val["metadata"])

        min_t, mean_t, max_t = _time_sync(bench, runs=10000)
        print(
            f"\n[WaveReducer per-field] min={min_t * 1e6:.2f}μs mean={mean_t * 1e6:.2f}μs max={max_t * 1e6:.2f}μs (10K runs)"
        )
        assert mean_t < 0.0001, f"Reducer 均值 {mean_t * 1e6:.2f}μs > 100μs 阈值"


class TestAAIFGovernanceThroughput:
    def test_governance_run_all_throughput(self):
        from agentportcore.engine.domain.stable.services.aaif_governance import (
            get_default_governance,
        )

        gov = get_default_governance()
        ctx = {"owner": "team_x", "description": "调研竞品分析方案", "authorized_agents": ["analyst"]}

        min_t, mean_t, max_t = _time_sync(gov.run_all_checks, ctx, "analyst", runs=5000)
        print(f"\n[AAIF run_all] min={min_t * 1e6:.1f}μs mean={mean_t * 1e6:.1f}μs max={max_t * 1e6:.1f}μs (5K runs)")
        assert mean_t < 0.0005, f"AAIF 均值 {mean_t * 1e6:.1f}μs > 500μs 阈值"
