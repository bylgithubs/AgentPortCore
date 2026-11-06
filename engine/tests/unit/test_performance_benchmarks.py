"""性能基准测试 — PlanMemory 检索 < 100ms, 单 wave 执行 < 5s."""
from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentportcore.engine.planning.plan_memory_service import PlanMemoryService
from agentportcore.engine.planning.execution_service import ExecutionService
from agentportcore.engine.orchestrator.security_gate import _detect_high_risk_tasks
from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts
from agentportcore.engine.planning.quality_gate import quality_gate_check
from agentportcore.engine.planning.preflight import preflight_dag_validate


class TestPlanMemoryPerformance:
    """PlanMemory 检索性能基准."""

    def test_embed_cache_get_p99_under_1ms(self):
        retriever = MagicMock()
        svc = PlanMemoryService(retriever=retriever)
        for i in range(1000):
            svc._embed_cache_set(f"key_{i}", [float(i)] * 10)

        latencies = []
        for i in range(1000):
            start = time.perf_counter()
            svc._embed_cache_get(f"key_{i}")
            latencies.append((time.perf_counter() - start) * 1000)

        p99 = sorted(latencies)[int(len(latencies) * 0.99)]
        assert p99 < 1.0, f"P99 embed cache get latency {p99:.3f}ms > 1ms"

    def test_infer_task_type_under_1ms(self):
        latencies = []
        for _ in range(1000):
            start = time.perf_counter()
            PlanMemoryService._infer_task_type("写一个Python函数分析数据", "L3")
            latencies.append((time.perf_counter() - start) * 1000)

        avg = sum(latencies) / len(latencies)
        assert avg < 1.0, f"avg infer_task_type latency {avg:.3f}ms > 1ms"


class TestSecurityGatePerformance:
    """SecurityGate 高危检测性能."""

    def test_high_risk_detect_100_tasks_under_10ms(self):
        tasks = [
            {"task_id": f"t{i}", "description": f"task {i} normal operation"}
            for i in range(100)
        ]
        plan = {"tasks": tasks}

        latencies = []
        for _ in range(100):
            start = time.perf_counter()
            _detect_high_risk_tasks(plan)
            latencies.append((time.perf_counter() - start) * 1000)

        avg = sum(latencies) / len(latencies)
        assert avg < 10.0, f"avg high_risk_detect for 100 tasks {avg:.3f}ms > 10ms"


class TestExecutionServicePerformance:
    """ExecutionService 工具方法性能."""

    def test_sanitize_pii_large_text_under_50ms(self):
        text = "用户手机号13800138000邮箱test@example.com IP192.168.1.1 " * 100

        latencies = []
        for _ in range(100):
            start = time.perf_counter()
            ExecutionService.sanitize_pii(text)
            latencies.append((time.perf_counter() - start) * 1000)

        avg = sum(latencies) / len(latencies)
        assert avg < 50.0, f"avg sanitize_pii for 4KB text {avg:.3f}ms > 50ms"

    def test_segment_plan_50_tasks_under_10ms(self):
        tasks = [
            {"task_id": f"t{i}", "depends_on": [f"t{i-1}"] if i > 0 else []}
            for i in range(50)
        ]
        plan = {"tasks": tasks, "synthesis_task_id": "t49"}

        latencies = []
        for _ in range(100):
            start = time.perf_counter()
            ExecutionService.segment_plan(plan, max_steps=8)
            latencies.append((time.perf_counter() - start) * 1000)

        avg = sum(latencies) / len(latencies)
        assert avg < 10.0, f"avg segment_plan for 50 tasks {avg:.3f}ms > 10ms"


class TestPipelinePerformance:
    """完整流水线节点性能 (不含 LLM/Agent 调用)."""

    def test_security_gate_plus_quality_gate_under_20ms(self):
        plan = {
            "tasks": [
                {"task_id": f"t{i}", "agent_slug": "a", "description": f"task {i}", "depends_on": [f"t{i-1}"] if i > 0 else []}
                for i in range(10)
            ],
            "synthesis_task_id": "t9",
        }
        state = {
            "plan": plan,
            "query": "test query",
            "iteration": 0,
            "task_results": {f"t{i}": "done" for i in range(10)},
        }

        latencies = []
        for _ in range(100):
            start = time.perf_counter()
            _detect_high_risk_tasks(plan)
            detect_resource_conflicts(plan)
            quality_gate_check(state)
            preflight_dag_validate(plan)
            latencies.append((time.perf_counter() - start) * 1000)

        avg = sum(latencies) / len(latencies)
        assert avg < 20.0, f"avg pipeline (sg+conflicts+qg+preflight) {avg:.3f}ms > 20ms"

    def test_single_wave_dispatch_under_5s(self):
        """单 wave 任务分发 (build_sends) 性能基准."""
        tasks = [
            {"task_id": f"t{i}", "agent_slug": "a", "description": f"task {i}", "depends_on": [f"t{i-1}"] if i > 0 else []}
            for i in range(20)
        ]
        plan = {"tasks": tasks, "synthesis_task_id": "t19"}

        latencies = []
        for _ in range(50):
            start = time.perf_counter()
            sends = ExecutionService.build_sends(plan)
            latencies.append((time.perf_counter() - start) * 1000)

        avg = sum(latencies) / len(latencies)
        assert avg < 5000.0, f"avg build_sends for 20 tasks {avg:.3f}ms > 5000ms"
        assert isinstance(sends, list)