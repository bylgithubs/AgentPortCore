from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.orchestrator.security_gate import (
    SecurityGateState,
    _detect_high_risk_tasks,
    high_risk_detect_node,
    pii_mask_node,
)
from agentportcore.engine.planning.execution_service import ExecutionService
from agentportcore.engine.planning.plan_memory_service import PlanMemoryService
from agentportcore.engine.planning.task_progress_store import TaskProgressStore
from agentportcore.engine.planning.model_router import ModelRouter
from agentportcore.engine.orchestrator.canary import EnhancedOrchestratorCanary


class TestSecurityGate:
    def test_detect_high_risk_tasks_delete_db(self):
        plan = {
            "tasks": [
                {"task_id": "t1", "description": "delete the database table users"},
                {"task_id": "t2", "description": "analyze the log file"},
            ]
        }
        result = _detect_high_risk_tasks(plan)
        assert "t1" in result
        assert "t2" not in result

    def test_detect_high_risk_tasks_grant_privilege(self):
        plan = {"tasks": [{"task_id": "t1", "description": "grant privilege to role admin"}]}
        assert _detect_high_risk_tasks(plan) == ["t1"]

    def test_detect_high_risk_tasks_production_modify(self):
        plan = {"tasks": [{"task_id": "t1", "description": "modify production cluster config"}]}
        assert _detect_high_risk_tasks(plan) == ["t1"]

    def test_detect_high_risk_tasks_exfiltrate(self):
        plan = {"tasks": [{"task_id": "t1", "description": "copy user credit card data"}]}
        assert _detect_high_risk_tasks(plan) == ["t1"]

    def test_detect_high_risk_safe_task(self):
        plan = {"tasks": [{"task_id": "t1", "description": "generate a summary report"}]}
        assert _detect_high_risk_tasks(plan) == []

    @pytest.mark.asyncio
    async def test_high_risk_detect_node(self):
        state: SecurityGateState = {
            "plan": {"tasks": [{"task_id": "t1", "description": "drop table users"}]}
        }
        result = await high_risk_detect_node(state)
        assert result["high_risk_tasks"] == ["t1"]
        assert len(result["security_log"]) == 1

    @pytest.mark.asyncio
    async def test_pii_mask_node(self):
        state: SecurityGateState = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "description": "call user 13800138000"},
                    {"task_id": "t2", "description": "email test@example.com"},
                ]
            }
        }
        result = await pii_mask_node(state)
        assert result["pii_masked"] is True
        tasks = result["plan"]["tasks"]
        assert "13800138000" not in tasks[0]["description"]
        assert "test@example.com" not in tasks[1]["description"]

    @pytest.mark.asyncio
    async def test_human_review_skips_when_no_high_risk(self):
        from agentportcore.engine.orchestrator.security_gate import human_review_node
        state: SecurityGateState = {"high_risk_tasks": []}
        result = await human_review_node(state)
        assert result["needs_human_review"] is False
        assert result["human_approved"] is True

    @pytest.mark.asyncio
    async def test_human_review_approved(self):
        from agentportcore.engine.orchestrator.security_gate import human_review_node
        state: SecurityGateState = {
            "high_risk_tasks": ["t1"],
            "plan": {"tasks": [{"task_id": "t1"}], "synthesis_task_id": "t1"},
        }
        with patch("agentportcore.engine.orchestrator.security_gate.interrupt") as mock_interrupt:
            mock_interrupt.return_value = {"approved": True}
            result = await human_review_node(state)
        assert result["needs_human_review"] is True
        assert result["human_approved"] is True
        assert result["blocked"] is False

    @pytest.mark.asyncio
    async def test_human_review_rejected(self):
        from agentportcore.engine.orchestrator.security_gate import human_review_node
        state: SecurityGateState = {
            "high_risk_tasks": ["t1"],
            "plan": {"tasks": [{"task_id": "t1"}], "synthesis_task_id": "t1"},
        }
        with patch("agentportcore.engine.orchestrator.security_gate.interrupt") as mock_interrupt:
            mock_interrupt.return_value = {"approved": False}
            result = await human_review_node(state)
        assert result["human_approved"] is False
        assert result["blocked"] is True
        assert result["block_reason"] == "human_rejected"

    @pytest.mark.asyncio
    async def test_human_review_string_response(self):
        from agentportcore.engine.orchestrator.security_gate import human_review_node
        state: SecurityGateState = {
            "high_risk_tasks": ["t1"],
            "plan": {"tasks": [{"task_id": "t1"}], "synthesis_task_id": "t1"},
        }
        with patch("agentportcore.engine.orchestrator.security_gate.interrupt") as mock_interrupt:
            mock_interrupt.return_value = "yes"
            result = await human_review_node(state)
        assert result["human_approved"] is True


class TestExecutionService:
    def test_sanitize_pii_phone(self):
        text = "call me at 13800138000 please"
        result = ExecutionService.sanitize_pii(text)
        assert "13800138000" not in result

    def test_sanitize_pii_email(self):
        text = "contact me at test@example.com"
        result = ExecutionService.sanitize_pii(text)
        assert "test@example.com" not in result
        assert "***" in result

    def test_sanitize_pii_external_hash(self):
        text = "contact me at test@example.com"
        result = ExecutionService.sanitize_pii(text, tier="external")
        assert "test@example.com" not in result
        assert "[HASH:" in result

    def test_sanitize_pii_ip(self):
        text = "server ip is 192.168.1.1 here"
        result = ExecutionService.sanitize_pii(text)
        assert "192.168.1.1" not in result

    def test_sanitize_pii_empty(self):
        assert ExecutionService.sanitize_pii("") == ""
        assert ExecutionService.sanitize_pii(None) is None

    def test_summarize_large_result_under_limit(self):
        text = "short text"
        assert ExecutionService.summarize_large_result(text, max_chars=100) == text

    def test_summarize_large_result_over_limit(self):
        text = "x" * 10000
        result = ExecutionService.summarize_large_result(text, max_chars=100)
        assert len(result) < 10000
        assert "truncated" in result

    def test_segment_plan_small(self):
        plan = {"tasks": [{"task_id": "t1", "depends_on": []}], "synthesis_task_id": "t1"}
        segments = ExecutionService.segment_plan(plan, max_steps=8)
        assert len(segments) == 1
        assert segments[0]["synthesis_task_id"] == "t1"

    def test_segment_plan_large(self):
        tasks = [
            {"task_id": f"t{i}", "depends_on": [f"t{i-1}"] if i > 0 else []}
            for i in range(10)
        ]
        plan = {"tasks": tasks, "synthesis_task_id": "t9"}
        segments = ExecutionService.segment_plan(plan, max_steps=4)
        assert len(segments) == 3
        assert segments[-1]["synthesis_task_id"] == "t9"

    def test_segment_plan_circular_dependency(self):
        tasks = [
            {"task_id": "t1", "depends_on": ["t2"]},
            {"task_id": "t2", "depends_on": ["t1"]},
        ]
        plan = {"tasks": tasks}
        segments = ExecutionService.segment_plan(plan, max_steps=1)
        assert len(segments) == 1

    def test_wrap_tools_returns_list(self):
        mock_tool = MagicMock()
        mock_tool.name = "test_tool"
        tools = ExecutionService.wrap_tools([mock_tool])
        assert isinstance(tools, list)
        assert len(tools) == 1


class TestTaskProgressStore:
    @staticmethod
    def _make_store() -> TaskProgressStore:
        from langgraph.store.memory import InMemoryStore
        return TaskProgressStore(store=InMemoryStore())

    @pytest.mark.asyncio
    async def test_get_completed_tasks_empty(self):
        store = self._make_store()
        assert await store.get_completed_tasks("thread_1") == []

    @pytest.mark.asyncio
    async def test_get_task_progress_not_found(self):
        store = self._make_store()
        assert await store.get_task_progress("thread_1", "t1") is None

    @pytest.mark.asyncio
    async def test_list_task_results_empty(self):
        store = self._make_store()
        assert await store.list_task_results("thread_1") == {}


class TestModelRouter:
    @pytest.mark.asyncio
    async def test_route_default(self):
        mock_loader = AsyncMock()
        mock_loader.load_all = AsyncMock(return_value={})
        router = ModelRouter(config_loader=mock_loader)
        cfg = await router.route("L2")
        assert cfg["temperature"] == 0.1
        assert cfg["fallbacks"] == []

    @pytest.mark.asyncio
    async def test_route_with_config(self):
        mock_loader = AsyncMock()
        mock_loader.load_all = AsyncMock(return_value={
            "model_routing": {
                "L1": {"model": "gpt-4o-mini", "temperature": 0.0, "fallbacks": ["gpt-3.5"]},
            }
        })
        router = ModelRouter(config_loader=mock_loader)
        cfg = await router.route("L1")
        assert cfg["model"] == "gpt-4o-mini"
        assert cfg["temperature"] == 0.0
        assert cfg["fallbacks"] == ["gpt-3.5"]

    @pytest.mark.asyncio
    async def test_route_fallback_to_l2(self):
        mock_loader = AsyncMock()
        mock_loader.load_all = AsyncMock(return_value={
            "model_routing": {
                "L2": {"model": "gpt-4o", "temperature": 0.1, "fallbacks": []},
            }
        })
        router = ModelRouter(config_loader=mock_loader)
        cfg = await router.route("L9")
        assert cfg["model"] == "gpt-4o"

    def test_invalidate(self):
        router = ModelRouter()
        router._routing = {"L1": {}}
        router.invalidate()
        assert router._routing is None


class TestPlanMemoryService:
    def test_embed_cache_memory_only(self):
        retriever = MagicMock()
        svc = PlanMemoryService(retriever=retriever)
        svc._embed_cache_set("key1", [0.1, 0.2])
        assert svc._embed_cache_get("key1") == [0.1, 0.2]

    def test_embed_cache_redis(self):
        import json
        retriever = MagicMock()
        mock_redis = MagicMock()
        mock_redis.get = MagicMock(return_value=json.dumps({"v": [0.3, 0.4]}))
        svc = PlanMemoryService(retriever=retriever, redis_client=mock_redis)
        result = svc._embed_cache_get("key2")
        assert result == [0.3, 0.4]

    def test_embed_cache_redis_set(self):
        import json
        retriever = MagicMock()
        mock_redis = MagicMock()
        svc = PlanMemoryService(retriever=retriever, redis_client=mock_redis)
        svc._embed_cache_set("key3", [0.5, 0.6])
        mock_redis.setex.assert_called_once()

    def test_infer_task_type_coding(self):
        assert PlanMemoryService._infer_task_type("写一个Python函数", None) == "coding"

    def test_infer_task_type_analysis(self):
        assert PlanMemoryService._infer_task_type("分析数据趋势", None) == "analysis"

    def test_infer_task_type_complex(self):
        assert PlanMemoryService._infer_task_type("复杂任务", "L4") == "complex"


class TestCanary:
    def test_should_use_enhanced_off(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "off", 100) is False

    def test_should_use_enhanced_on(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "on", 100) is True

    def test_should_use_enhanced_shadow(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "shadow", 100) is False

    def test_should_use_enhanced_canary_0(self):
        c = EnhancedOrchestratorCanary()
        assert c.should_use_enhanced("t1", "canary", 0) is False

    def test_record_result_success(self):
        c = EnhancedOrchestratorCanary()
        c.record_result(True)
        stats = c.get_stats()
        assert stats["total"] == 1
        assert stats["errors"] == 0

    def test_record_result_error_triggers_rollback(self):
        c = EnhancedOrchestratorCanary()
        for _ in range(12):
            c.record_result(False)
        stats = c.get_stats()
        assert stats["rollback_active"] is True
        assert c.should_use_enhanced("t1", "on", 100) is False

    def test_get_stats_empty(self):
        c = EnhancedOrchestratorCanary()
        stats = c.get_stats()
        assert stats["total"] == 0
        assert stats["error_rate"] == 0.0


class TestResourceConflictSerialization:
    """资源冲突串行化 — 冲突任务自动添加依赖避免并行写."""

    def test_serialize_write_write_conflict(self):
        from agentportcore.engine.orchestrator.unified_orchestrator import _serialize_conflicting_tasks

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users", "depends_on": []},
                {"task_id": "t2", "description": "delete from table users", "depends_on": []},
            ]
        }
        conflicts = [
            {"task_a": "t1", "task_b": "t2", "resource": "table:users", "type": "write-write"}
        ]
        _serialize_conflicting_tasks(plan, conflicts)
        deps_t2 = plan["tasks"][1]["depends_on"]
        assert "t1" in deps_t2

    def test_serialize_skips_existing_dependency(self):
        from agentportcore.engine.orchestrator.unified_orchestrator import _serialize_conflicting_tasks

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users", "depends_on": []},
                {"task_id": "t2", "description": "delete from table users", "depends_on": ["t1"]},
            ]
        }
        conflicts = [
            {"task_a": "t1", "task_b": "t2", "resource": "table:users", "type": "write-write"}
        ]
        _serialize_conflicting_tasks(plan, conflicts)
        assert plan["tasks"][1]["depends_on"] == ["t1"]

    def test_serialize_no_conflict_no_change(self):
        from agentportcore.engine.orchestrator.unified_orchestrator import _serialize_conflicting_tasks

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "read table users", "depends_on": []},
                {"task_id": "t2", "description": "read table orders", "depends_on": []},
            ]
        }
        original_deps = [list(t["depends_on"]) for t in plan["tasks"]]
        _serialize_conflicting_tasks(plan, [])
        assert [list(t["depends_on"]) for t in plan["tasks"]] == original_deps

    def test_serialize_indirect_dependency_skipped(self):
        from agentportcore.engine.orchestrator.unified_orchestrator import _serialize_conflicting_tasks

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users", "depends_on": []},
                {"task_id": "t2", "description": "read table users", "depends_on": ["t1"]},
                {"task_id": "t3", "description": "delete table users", "depends_on": ["t2"]},
            ]
        }
        conflicts = [
            {"task_a": "t1", "task_b": "t3", "resource": "table:users", "type": "write-write"}
        ]
        _serialize_conflicting_tasks(plan, conflicts)
        assert plan["tasks"][2]["depends_on"] == ["t2"]


class TestExtensionInvokeOnExecute:
    """扩展点 on_execute — 任务执行后结果后处理."""

    @pytest.mark.asyncio
    async def test_invoke_on_execute_no_extensions(self):
        from agentportcore.engine.orchestrator.extension_registry import (
            _EXTENSION_REGISTRY,
            invoke_on_execute,
        )
        original = dict(_EXTENSION_REGISTRY)
        _EXTENSION_REGISTRY.clear()
        try:
            result = await invoke_on_execute({"task_id": "t1"}, "raw result")
            assert result == "raw result"
        finally:
            _EXTENSION_REGISTRY.clear()
            _EXTENSION_REGISTRY.update(original)

    @pytest.mark.asyncio
    async def test_invoke_on_execute_with_extension(self):
        from agentportcore.engine.orchestrator.extension_registry import (
            _EXTENSION_REGISTRY,
            invoke_on_execute,
            register_extension,
        )

        class FileExt:
            name = "file_pipeline"

            async def on_execute(self, task, result):
                return f"[FILE]{result}[/FILE]"

        original = dict(_EXTENSION_REGISTRY)
        _EXTENSION_REGISTRY.clear()
        try:
            register_extension(FileExt())
            result = await invoke_on_execute({"task_id": "t1"}, "hello")
            assert result == "[FILE]hello[/FILE]"
        finally:
            _EXTENSION_REGISTRY.clear()
            _EXTENSION_REGISTRY.update(original)

    @pytest.mark.asyncio
    async def test_invoke_on_execute_extension_error_skipped(self):
        from agentportcore.engine.orchestrator.extension_registry import (
            _EXTENSION_REGISTRY,
            invoke_on_execute,
            register_extension,
        )

        class BadExt:
            name = "bad"

            async def on_execute(self, task, result):
                raise RuntimeError("boom")

        original = dict(_EXTENSION_REGISTRY)
        _EXTENSION_REGISTRY.clear()
        try:
            register_extension(BadExt())
            result = await invoke_on_execute({"task_id": "t1"}, "keep this")
            assert result == "keep this"
        finally:
            _EXTENSION_REGISTRY.clear()
            _EXTENSION_REGISTRY.update(original)


class TestResourceConflictsExtended:
    """资源冲突检测 — 多key冲突、读写冲突、依赖跳过."""

    def test_write_read_conflict(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users set name", "depends_on": []},
                {"task_id": "t2", "description": "select * from table users", "depends_on": []},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        types = {c["type"] for c in conflicts}
        assert "write-read" in types

    def test_multi_key_conflicts(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users set name", "depends_on": []},
                {"task_id": "t2", "description": "delete from table users", "depends_on": []},
                {"task_id": "t3", "description": "update table orders set status", "depends_on": []},
                {"task_id": "t4", "description": "drop table orders", "depends_on": []},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert len(conflicts) >= 2
        resources = {c["resource"] for c in conflicts}
        assert any("users" in r for r in resources)
        assert any("orders" in r for r in resources)

    def test_dependent_tasks_no_conflict(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users set name", "depends_on": []},
                {"task_id": "t2", "description": "delete from table users", "depends_on": ["t1"]},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []


class TestQualityGateExtended:
    """质量门禁 — 多维度失败校验."""

    def test_quality_gate_synthesis_task_not_in_tasks_fails(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "agent_slug": "a", "description": "task1", "depends_on": []},
                ],
                "synthesis_task_id": "t999",
            },
            "query": "test",
            "iteration": 0,
            "task_results": {"t1": "done"},
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False

    def test_quality_gate_dependency_incomplete_fails(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "agent_slug": "a", "description": "task1", "depends_on": []},
                    {"task_id": "t2", "agent_slug": "b", "description": "task2", "depends_on": ["t1"]},
                ],
                "synthesis_task_id": "t2",
            },
            "query": "test",
            "iteration": 0,
            "task_results": {"t2": "done"},
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False

    def test_quality_gate_high_error_rate_fails(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "agent_slug": "a", "description": "task1", "depends_on": []},
                    {"task_id": "t2", "agent_slug": "b", "description": "task2", "depends_on": ["t1"]},
                ],
                "synthesis_task_id": "t2",
            },
            "query": "test",
            "iteration": 0,
            "task_results": {"t1": "[ERROR] fail", "t2": "[ERROR] fail"},
        }
        passed, reasons = quality_gate_check(state)
        assert passed is False


class TestConfigLoadersFallback:
    """配置加载 — PG不可用时回退默认值."""

    def test_load_security_config_fallback(self):
        from agentportcore.engine.orchestrator.security_gate import (
            _build_dangerous_patterns,
            _load_security_config,
        )
        cfg = _load_security_config()
        assert "high_risk_actions" in cfg
        patterns = _build_dangerous_patterns(cfg["high_risk_actions"])
        assert len(patterns) > 0

    def test_load_pii_patterns_fallback(self):
        from agentportcore.engine.planning.execution_service import _load_pii_patterns
        patterns = _load_pii_patterns()
        assert len(patterns) > 0

    def test_load_plan_memory_config_fallback(self):
        from agentportcore.engine.planning.plan_memory_service import _load_plan_memory_config
        cfg = _load_plan_memory_config()
        assert "min_similarity" in cfg
        assert "top_k" in cfg

    def test_load_tool_execution_config_fallback(self):
        from agentportcore.engine.planning.execution_service import _load_tool_execution_config
        cfg = _load_tool_execution_config()
        assert "result_max_chars" in cfg
        assert "retry" in cfg


class TestFromConfigFactories:
    """from_config 工厂方法 — PG加载失败时使用默认值创建实例."""

    def test_execution_service_from_config(self):
        from agentportcore.engine.planning.execution_service import ExecutionService
        svc = ExecutionService.from_config()
        assert svc._result_max_chars == 8000
        assert svc._retry_config["max_attempts"] == 3

    def test_plan_memory_service_from_config(self):
        from agentportcore.engine.planning.plan_memory_service import PlanMemoryService
        retriever = MagicMock()
        with patch(
            "agentportcore.engine.infrastructure.postgres.connection.psycopg_connect",
            side_effect=RuntimeError("pg unavailable"),
        ):
            svc = PlanMemoryService.from_config(retriever=retriever)
        assert svc.min_similarity == 0.85
        assert svc.top_k == 50


class TestFailurePrediction:
    """FailurePredictor — 失败风险预测与预防性动作."""

    def test_no_risk_when_no_history(self):
        from agentportcore.engine.planning.failure_prediction import FailurePredictor
        p = FailurePredictor({"enabled": True, "high_risk_threshold": 0.7})
        result = p.assess_risk(agent_slug="primary")
        assert result["risk_score"] == 0.0
        assert result["high_risk"] is False

    def test_tool_failure_risk_increases_with_failures(self):
        from agentportcore.engine.planning.failure_prediction import FailurePredictor
        p = FailurePredictor({"enabled": True, "high_risk_threshold": 0.7})
        for _ in range(10):
            p.record_tool_call("search", success=False, latency_ms=100)
        risk = p.predict_tool_risk("search")
        assert risk >= 0.5

    def test_high_risk_triggers_preemptive_action(self):
        from agentportcore.engine.planning.failure_prediction import FailurePredictor
        p = FailurePredictor({
            "enabled": True,
            "high_risk_threshold": 0.3,
            "preemptive_actions": {
                "tool_failure_risk": "pre_switch_alternate_tool",
            },
        })
        for _ in range(10):
            p.record_tool_call("search", success=False, latency_ms=100)
        result = p.assess_risk(tool_name="search")
        assert result["high_risk"] is True
        assert result["preemptive_action"] == "pre_switch_alternate_tool"

    def test_data_quality_risk(self):
        from agentportcore.engine.planning.failure_prediction import FailurePredictor
        p = FailurePredictor({"enabled": True, "high_risk_threshold": 0.7})
        result = p.assess_risk(data_quality_score=0.1)
        assert result["signals"]["data_quality_risk"] >= 0.8

    def test_disabled_predictor_returns_no_risk(self):
        from agentportcore.engine.planning.failure_prediction import FailurePredictor
        p = FailurePredictor({"enabled": False})
        for _ in range(10):
            p.record_tool_call("search", success=False, latency_ms=100)
        result = p.assess_risk(tool_name="search")
        assert result["risk_score"] == 0.0
        assert result["high_risk"] is False


class TestTenantCircuitBreaker:
    """租户级熔断器 — 单租户故障不影响其他租户."""

    def test_default_tenant_always_allowed(self):
        from agentportcore.engine.infrastructure.cache.redis_cache import tenant_circuit_breaker_check
        result = asyncio.run(tenant_circuit_breaker_check("default"))
        assert result is True

    def test_no_redis_allows_request(self):
        from agentportcore.engine.infrastructure.cache import redis_cache
        with patch.object(redis_cache, "get_redis", return_value=None):
            result = asyncio.run(redis_cache.tenant_circuit_breaker_check("tenant_a"))
            assert result is True

    def test_open_state_blocks_request(self):
        from agentportcore.engine.infrastructure.cache import redis_cache
        mock_redis = MagicMock()
        mock_redis.get = AsyncMock(return_value=b"open")
        with patch.object(redis_cache, "get_redis", return_value=mock_redis):
            result = asyncio.run(redis_cache.tenant_circuit_breaker_check("tenant_a"))
            assert result is False

    def test_consecutive_failures_trip_breaker(self):
        from agentportcore.engine.infrastructure.cache import redis_cache
        mock_redis = MagicMock()
        mock_redis.incr = AsyncMock(side_effect=[1, 2, 3, 4, 5])
        mock_redis.expire = AsyncMock()
        mock_redis.setex = AsyncMock()
        with patch.object(redis_cache, "get_redis", return_value=mock_redis):
            for i in range(5):
                asyncio.run(redis_cache.tenant_circuit_breaker_record_failure("tenant_a", consecutive_failure_threshold=5))
            assert mock_redis.setex.called


class TestTokenBudgetDegradation:
    """Token 超支降级 — 预算超支时切换到更便宜模型."""

    def test_no_degradation_when_no_run_id(self):
        from agentportcore.engine.planning.llm_gateway import LLMGateway
        gw = LLMGateway()
        result = gw._maybe_degrade_model_for_budget(None, "openai", "gpt-4o")
        assert result == "gpt-4o"

    def test_no_degradation_when_under_budget(self):
        from agentportcore.engine.planning.llm_gateway import LLMGateway
        from agentportcore.engine.infrastructure.audit.token_budget import token_budget_manager
        gw = LLMGateway()
        token_budget_manager.set_budget("run_under", limit=100000)
        token_budget_manager.record_usage("run_under", 1000, 500)
        result = gw._maybe_degrade_model_for_budget("run_under", "openai", "gpt-4o")
        assert result == "gpt-4o"

    def test_degradation_when_over_budget(self):
        from agentportcore.engine.planning.llm_gateway import LLMGateway
        from agentportcore.engine.infrastructure.audit.token_budget import token_budget_manager
        gw = LLMGateway()
        token_budget_manager.set_budget("run_over", limit=10000)
        token_budget_manager.record_usage("run_over", 5000, 4000)
        result = gw._maybe_degrade_model_for_budget("run_over", "openai", "gpt-4o")
        assert result == "gpt-4o-mini"


class TestCostGrowthControl:
    """成本增长控制 — 按复杂度分层限制 + 全局软硬限制."""

    def test_check_cost_ok_when_under_soft(self):
        from agentportcore.engine.orchestrator.loop_engineering import LoopEngineer
        le = LoopEngineer()
        le._config = dict(le.DEFAULT_CONFIG)
        assert le.check_cost(10.0) == "OK"

    def test_check_cost_soft_warn(self):
        from agentportcore.engine.orchestrator.loop_engineering import LoopEngineer
        le = LoopEngineer()
        le._config = dict(le.DEFAULT_CONFIG)
        assert le.check_cost(60.0) == "SOFT_WARN"

    def test_check_cost_hard_block(self):
        from agentportcore.engine.orchestrator.loop_engineering import LoopEngineer
        le = LoopEngineer()
        le._config = dict(le.DEFAULT_CONFIG)
        assert le.check_cost(250.0) == "HARD_BLOCK"

    def test_check_cost_by_complexity_l1_block(self):
        from agentportcore.engine.orchestrator.loop_engineering import LoopEngineer
        le = LoopEngineer()
        le._config = dict(le.DEFAULT_CONFIG)
        assert le.check_cost_by_complexity(2.0, "L1") == "TIER_BLOCK"

    def test_check_cost_by_complexity_l4_allows_higher(self):
        from agentportcore.engine.orchestrator.loop_engineering import LoopEngineer
        le = LoopEngineer()
        le._config = dict(le.DEFAULT_CONFIG)
        assert le.check_cost_by_complexity(5.0, "L4") == "OK"
        assert le.check_cost_by_complexity(25.0, "L4") == "TIER_WARN"
        assert le.check_cost_by_complexity(35.0, "L4") == "TIER_BLOCK"


class TestRBACFieldMasking:
    """RBAC 字段级脱敏 — 按角色对敏感字段脱敏."""

    def test_admin_no_masking(self):
        from agentportcore.engine.orchestrator.extensions import RBACExtension
        ext = RBACExtension()
        data = {"email": "user@example.com", "phone": "13800138000", "name": "Alice"}
        result = ext.mask_fields_by_role(data, "admin")
        assert result["email"] == "user@example.com"
        assert result["phone"] == "13800138000"

    def test_analyst_masks_pii(self):
        from agentportcore.engine.orchestrator.extensions import RBACExtension
        ext = RBACExtension()
        data = {"email": "user@example.com", "phone": "13800138000", "name": "Alice"}
        result = ext.mask_fields_by_role(data, "analyst")
        assert result["email"] != "user@example.com"
        assert result["phone"] != "13800138000"
        assert result["name"] == "Alice"

    def test_viewer_masks_all_sensitive(self):
        from agentportcore.engine.orchestrator.extensions import RBACExtension
        ext = RBACExtension()
        data = {"email": "user@example.com", "phone": "13800138000", "salary": 50000, "name": "Alice"}
        result = ext.mask_fields_by_role(data, "viewer")
        assert result["salary"] != 50000
        assert result["name"] == "Alice"

    def test_invalidate_cache(self):
        from agentportcore.engine.orchestrator.extensions import RBACExtension
        ext = RBACExtension()
        ext._permission_cache["key"] = (True, 0)
        ext.invalidate_permission_cache()
        assert len(ext._permission_cache) == 0


class TestConstraintModeling:
    """5类约束建模 — time/resource/permission/compliance/cost."""

    def test_all_constraints_satisfied(self):
        from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
        cm = ConstraintModeler()
        plan = {"tasks": [{"description": "simple task", "timeout_seconds": 10}]}
        result = asyncio.run(cm.validate(plan, context={}))
        assert result.all_satisfied is True
        assert result.satisfaction_rate == 1.0

    def test_cost_constraint_violation(self):
        from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
        cm = ConstraintModeler({"constraint_conflict_strategy": "block"})
        plan = {"tasks": [{"description": "task"}], "estimated_cost_usd": 100}
        result = asyncio.run(cm.validate(plan, context={"budget_usd": 10}))
        assert result.all_satisfied is False
        cost_results = [r for r in result.results if r.constraint_type == "cost"]
        assert cost_results and not cost_results[0].satisfied

    def test_degrade_cost_constraint(self):
        from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
        cm = ConstraintModeler({"constraint_conflict_strategy": "degrade"})
        plan = {"tasks": [{"description": "task"}], "estimated_cost_usd": 100}
        result = asyncio.run(cm.validate(plan, context={"budget_usd": 10}))
        assert result.all_satisfied is True
        assert "cost" in result.degraded_constraints

    def test_time_constraint_violation(self):
        from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
        cm = ConstraintModeler({"constraint_conflict_strategy": "block"})
        plan = {"tasks": [{"description": "task", "timeout_seconds": 100}]}
        result = asyncio.run(cm.validate(plan, context={"deadline": 10}))
        time_results = [r for r in result.results if r.constraint_type == "time"]
        assert time_results and not time_results[0].satisfied

    def test_resource_constraint_violation(self):
        from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
        cm = ConstraintModeler({"constraint_conflict_strategy": "block"})
        plan = {"tasks": [{"description": "task"}], "required_resources": {"cpu": 4}}
        result = asyncio.run(cm.validate(plan, context={"available_resources": {"cpu": 2}}))
        resource_results = [r for r in result.results if r.constraint_type == "resource"]
        assert resource_results and not resource_results[0].satisfied

    def test_compliance_not_degradable(self):
        from agentportcore.engine.planning.constraint_modeling import ConstraintModeler
        cm = ConstraintModeler({"constraint_conflict_strategy": "degrade"})
        plan = {"tasks": [{"description": "query password field"}]}
        result = asyncio.run(cm.validate(plan, context={"pii_masking_enabled": False}))
        compliance_results = [r for r in result.results if r.constraint_type == "compliance"]
        assert compliance_results and not compliance_results[0].satisfied
        assert result.all_satisfied is False


class TestClarificationControl:
    """澄清控制 — ≤2轮≤3问+隐含约束分类提取+问题质量校验."""

    def test_max_rounds(self):
        from agentportcore.engine.orchestrator.clarify import ClarificationControl
        ctrl = ClarificationControl(max_rounds=2)
        assert ctrl.can_clarify(0) is True
        assert ctrl.can_clarify(1) is True
        assert ctrl.can_clarify(2) is False

    def test_max_questions_per_round(self):
        from agentportcore.engine.orchestrator.clarify import ClarificationControl
        ctrl = ClarificationControl(max_questions_per_round=3)
        questions = ["q1?", "q2?", "q3?", "q4?", "q5?"]
        limited = ctrl.limit_questions(questions)
        assert len(limited) == 3

    def test_implicit_constraint_extraction(self):
        from agentportcore.engine.orchestrator.clarify import ClarificationControl
        ctrl = ClarificationControl()
        constraints = ctrl.extract_implicit_constraints("需要合规审计和权限审批，SLA要求99.9%")
        assert any(c.startswith("compliance") for c in constraints)
        assert any(c.startswith("permission") for c in constraints)
        assert any(c.startswith("business") for c in constraints)

    def test_question_redundancy(self):
        from agentportcore.engine.orchestrator.clarify import ClarificationControl
        ctrl = ClarificationControl()
        asked = {"你期望的结果是什么？"}
        new_questions = ["你期望的结果是什么？", "有什么约束条件吗？"]
        deduped = ctrl.check_question_redundancy(new_questions, asked)
        assert len(deduped) == 1
        assert deduped[0] == "有什么约束条件吗？"


class TestAlertErrorClassification:
    """告警错误四分类 + checkpoint/Trace关联."""

    def test_classify_tool_failure(self):
        from agentportcore.engine.infrastructure.observability.alert_service import classify_error, ErrorCategory
        assert classify_error("tool_timeout: tool call failed") == ErrorCategory.TOOL_FAILURE

    def test_classify_data_error(self):
        from agentportcore.engine.infrastructure.observability.alert_service import classify_error, ErrorCategory
        assert classify_error("json_decode error: invalid schema") == ErrorCategory.DATA_ERROR

    def test_classify_external_dependency(self):
        from agentportcore.engine.infrastructure.observability.alert_service import classify_error, ErrorCategory
        assert classify_error("connection_error: postgres unavailable", "ConnectionError") == ErrorCategory.EXTERNAL_DEPENDENCY

    def test_classify_default_agent_exception(self):
        from agentportcore.engine.infrastructure.observability.alert_service import classify_error, ErrorCategory
        assert classify_error("some unknown error") == ErrorCategory.AGENT_EXCEPTION

    def test_associate_checkpoint_trace(self):
        from agentportcore.engine.infrastructure.observability.alert_service import associate_checkpoint_trace
        extra = {"checkpoint_id": "cp-123", "thread_id": "thread-456"}
        result = associate_checkpoint_trace(extra)
        assert result["checkpoint_id"] == "cp-123"


class TestTaskDecomposition:
    """任务拆解 — 单任务≤3原子动作+隐式依赖识别+边界无重叠."""

    def test_atomic_actions_limit(self):
        from agentportcore.engine.planning.task_decomposition import TaskDecomposer
        td = TaskDecomposer({"max_atomic_actions_per_task": 3})
        plan = {"tasks": [{"id": "t1", "atomic_actions": ["a1", "a2", "a3", "a4"], "description": "task"}]}
        result = td.validate(plan)
        assert result.valid is False
        assert any("atomic actions" in v for v in result.violations)

    def test_valid_decomposition(self):
        from agentportcore.engine.planning.task_decomposition import TaskDecomposer
        td = TaskDecomposer({"max_atomic_actions_per_task": 3})
        plan = {"tasks": [{"id": "t1", "atomic_actions": ["a1", "a2"], "description": "valid task"}]}
        result = td.validate(plan)
        assert result.valid is True

    def test_implicit_dependency_detection(self):
        from agentportcore.engine.planning.task_decomposition import TaskDecomposer
        td = TaskDecomposer()
        plan = {"tasks": [
            {"id": "t1", "outputs": ["user_list"], "description": "fetch users"},
            {"id": "t2", "inputs": ["user_list"], "description": "process users"},
        ]}
        result = td.validate(plan)
        assert any(d["from"] == "t1" and d["to"] == "t2" for d in result.implicit_dependencies)

    def test_overlap_detection(self):
        from agentportcore.engine.planning.task_decomposition import TaskDecomposer
        td = TaskDecomposer()
        plan = {"tasks": [
            {"id": "t1", "resources": ["db"], "description": "task1"},
            {"id": "t2", "resources": ["db"], "description": "task2"},
        ]}
        result = td.validate(plan)
        assert len(result.overlaps) > 0

    def test_boundary_clarity_check(self):
        from agentportcore.engine.planning.task_decomposition import TaskDecomposer
        td = TaskDecomposer({"boundary_clarity_check": True})
        plan = {"tasks": [{"id": "t1", "description": ""}]}
        result = td.validate(plan)
        assert result.valid is False
        assert any("boundary" in v for v in result.violations)


class TestConfidenceGate:
    def test_evaluate_passes_high_confidence(self):
        from agentportcore.engine.planning.confidence_gate import ConfidenceGate
        gate = ConfidenceGate(min_confidence=0.85)
        plan = {"tasks": [{"task_id": "t1"}, {"task_id": "t2"}]}
        score, passed = gate.evaluate(
            plan,
            constraint_satisfaction_rate=1.0,
            executability_score=1.0,
        )
        assert passed is True
        assert score >= 0.85

    def test_evaluate_fails_low_confidence(self):
        from agentportcore.engine.planning.confidence_gate import ConfidenceGate
        gate = ConfidenceGate(min_confidence=0.85)
        plan = {"tasks": [{"task_id": "t1"}]}
        score, passed = gate.evaluate(
            plan,
            constraint_satisfaction_rate=0.3,
            executability_score=0.3,
        )
        assert passed is False

    def test_should_replan_within_max_rounds(self):
        from agentportcore.engine.planning.confidence_gate import ConfidenceGate
        gate = ConfidenceGate(max_replan_rounds=2)
        need_replan, degrade = gate.should_replan(replan_rounds=0, passed=False)
        assert need_replan is True
        assert degrade is False

    def test_should_degrade_after_max_rounds(self):
        from agentportcore.engine.planning.confidence_gate import ConfidenceGate
        gate = ConfidenceGate(max_replan_rounds=2)
        need_replan, degrade = gate.should_replan(replan_rounds=2, passed=False)
        assert need_replan is False
        assert degrade is True

    def test_no_replan_when_passed(self):
        from agentportcore.engine.planning.confidence_gate import ConfidenceGate
        gate = ConfidenceGate()
        need_replan, degrade = gate.should_replan(replan_rounds=0, passed=True)
        assert need_replan is False
        assert degrade is False

    def test_empty_plan_zero_coverage(self):
        from agentportcore.engine.planning.confidence_gate import ConfidenceGate
        gate = ConfidenceGate()
        score, passed = gate.evaluate({})
        assert score < 1.0


class TestConflictManager:
    def test_detect_circular_dependency(self):
        from agentportcore.engine.planning.conflict_management import ConflictManager
        cm = ConflictManager()
        plan = {"tasks": [
            {"task_id": "t1", "requires": ["t2"]},
            {"task_id": "t2", "requires": ["t1"]},
        ]}
        conflicts = cm.detect_all(plan)
        circular = [c for c in conflicts if c.conflict_type == "circular_dependency"]
        assert len(circular) > 0

    def test_detect_goal_conflict(self):
        from agentportcore.engine.planning.conflict_management import ConflictManager
        cm = ConflictManager()
        plan = {"tasks": [
            {"task_id": "t1", "description": "delete the user table"},
            {"task_id": "t2", "description": "create new records in user table"},
        ]}
        conflicts = cm.detect_all(plan)
        goals = [c for c in conflicts if c.conflict_type == "goal_conflict"]
        assert len(goals) > 0

    def test_detect_data_conflict(self):
        from agentportcore.engine.planning.conflict_management import ConflictManager
        cm = ConflictManager()
        plan = {"tasks": [
            {"task_id": "t1", "outputs": ["result.csv"]},
            {"task_id": "t2", "outputs": ["result.csv"]},
        ]}
        conflicts = cm.detect_all(plan)
        data = [c for c in conflicts if c.conflict_type == "data_conflict"]
        assert len(data) > 0

    def test_resolve_circular_returns_replan(self):
        from agentportcore.engine.planning.conflict_management import ConflictManager, Conflict
        cm = ConflictManager()
        conflict = Conflict(
            conflict_type="circular_dependency",
            description="cycle",
            involved_tasks=["t1", "t2"],
        )
        res = cm.resolve(conflict)
        assert res.strategy == "replan"
        assert res.resolved is True

    def test_resolve_resource_contention_returns_serialize(self):
        from agentportcore.engine.planning.conflict_management import ConflictManager, Conflict
        cm = ConflictManager()
        conflict = Conflict(
            conflict_type="resource_contention",
            description="write-write",
            involved_tasks=["t1", "t2"],
        )
        res = cm.resolve(conflict)
        assert res.strategy == "serialize"

    def test_no_conflict_clean_plan(self):
        from agentportcore.engine.planning.conflict_management import ConflictManager
        cm = ConflictManager()
        plan = {"tasks": [
            {"task_id": "t1", "requires": [], "description": "read data"},
            {"task_id": "t2", "requires": ["t1"], "description": "process data"},
        ]}
        conflicts = cm.detect_all(plan)
        assert len(conflicts) == 0


class TestBusinessRuleWatcher:
    def test_register_and_check_no_change(self):
        from agentportcore.engine.planning.business_rule_watcher import BusinessRuleWatcher
        w = BusinessRuleWatcher()
        w.register_rule("rule_a", 1)
        changed, msg = w.check_and_notify("rule_a", 1)
        assert changed is False

    def test_check_version_change(self):
        from agentportcore.engine.planning.business_rule_watcher import BusinessRuleWatcher
        w = BusinessRuleWatcher()
        w.register_rule("rule_a", 1)
        changed, msg = w.check_and_notify("rule_a", 2)
        assert changed is True
        assert "1" in msg and "2" in msg

    def test_mark_and_check_run_affected(self):
        from agentportcore.engine.planning.business_rule_watcher import BusinessRuleWatcher
        w = BusinessRuleWatcher()
        w.mark_run_affected("run_123")
        assert w.is_run_affected("run_123") is True
        w.clear_run("run_123")
        assert w.is_run_affected("run_123") is False

    def test_get_stale_rules(self):
        from agentportcore.engine.planning.business_rule_watcher import BusinessRuleWatcher
        w = BusinessRuleWatcher()
        w.VERSION_CHECK_INTERVAL = 0
        w.register_rule("rule_a", 1)
        import time
        time.sleep(0.01)
        stale = w.get_stale_rules()
        assert "rule_a" in stale


class TestToolHealthChecker:
    def test_health_status_default_healthy(self):
        from agentportcore.engine.planning.tool_health import ToolHealthChecker
        checker = ToolHealthChecker(config={"enabled": True})
        assert checker.get_health_status("unknown_tool") is True

    def test_record_failure_marks_unhealthy(self):
        from agentportcore.engine.planning.tool_health import ToolHealthChecker
        checker = ToolHealthChecker(config={
            "enabled": True,
            "unhealthy_threshold_failures": 2,
        })
        checker._record_failure("tool_a")
        checker._record_failure("tool_a")
        assert checker.get_health_status("tool_a") is False

    def test_record_success_restores_health(self):
        from agentportcore.engine.planning.tool_health import ToolHealthChecker
        checker = ToolHealthChecker(config={
            "enabled": True,
            "unhealthy_threshold_failures": 1,
            "healthy_threshold_successes": 1,
        })
        checker._record_failure("tool_a")
        assert checker.get_health_status("tool_a") is False
        checker._record_success("tool_a")
        assert checker.get_health_status("tool_a") is True

    def test_get_stats(self):
        from agentportcore.engine.planning.tool_health import ToolHealthChecker
        checker = ToolHealthChecker(config={"enabled": True})
        stats = checker.get_stats()
        assert "total_tools" in stats
        assert "unhealthy_count" in stats


class TestToolSchemaWatcher:
    def test_refresh_no_change_first_time(self):
        from agentportcore.engine.planning.tool_health import ToolSchemaWatcher
        watcher = ToolSchemaWatcher()
        tool = MagicMock()
        tool.args_schema = {"type": "object"}
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as mock_reg:
            mock_reg.get.return_value = tool
            result = asyncio.run(watcher.refresh_if_mismatch("task_1", ["tool_a"]))
        assert result is False

    def test_refresh_detects_change(self):
        from agentportcore.engine.planning.tool_health import ToolSchemaWatcher
        watcher = ToolSchemaWatcher()
        tool_v1 = MagicMock()
        tool_v1.args_schema = {"type": "object", "v": 1}
        tool_v2 = MagicMock()
        tool_v2.args_schema = {"type": "object", "v": 2}
        with patch("agentportcore.engine.interfaces.tool_registry.tool_registry") as mock_reg:
            mock_reg.get.return_value = tool_v1
            asyncio.run(watcher.refresh_if_mismatch("task_1", ["tool_a"]))
            mock_reg.get.return_value = tool_v2
            result = asyncio.run(watcher.refresh_if_mismatch("task_1", ["tool_a"]))
        assert result is True
        assert watcher.is_affected("task_1") is True

    def test_clear_affected(self):
        from agentportcore.engine.planning.tool_health import ToolSchemaWatcher
        watcher = ToolSchemaWatcher()
        watcher._affected_tasks.add("task_1")
        watcher.clear_affected("task_1")
        assert watcher.is_affected("task_1") is False


class TestSharedCheckpointer:
    @pytest.mark.asyncio
    async def test_singleton_returns_same_instance(self):
        import agentportcore.engine.infrastructure.checkpoint.shared_checkpointer as sc
        sc._shared_saver = None
        sc._shared_pool = None
        with patch("agentportcore.engine.config.settings.get_settings") as mock_get:
            mock_settings = MagicMock()
            mock_settings.database_url = None
            mock_get.return_value = mock_settings
            first = await sc.get_shared_checkpointer()
            second = await sc.get_shared_checkpointer()
        assert first is second
        info = sc.get_checkpointer_info()
        assert "Saver" in info["type"]

    @pytest.mark.asyncio
    async def test_concurrent_initialization_once(self):
        import agentportcore.engine.infrastructure.checkpoint.shared_checkpointer as sc
        sc._shared_saver = None
        sc._shared_pool = None
        with patch("agentportcore.engine.config.settings.get_settings") as mock_get:
            mock_settings = MagicMock()
            mock_settings.database_url = None
            mock_get.return_value = mock_settings
            results = await asyncio.gather(*[sc.get_shared_checkpointer() for _ in range(5)])
        assert all(r is results[0] for r in results)

    @pytest.mark.asyncio
    async def test_fallback_memory_when_no_db(self):
        import agentportcore.engine.infrastructure.checkpoint.shared_checkpointer as sc
        sc._shared_saver = None
        sc._shared_pool = None
        with patch("agentportcore.engine.config.settings.get_settings") as mock_get:
            mock_settings = MagicMock()
            mock_settings.database_url = None
            mock_get.return_value = mock_settings
            saver = await sc.get_shared_checkpointer()
        assert saver is not None
        from langgraph.checkpoint.memory import MemorySaver
        assert isinstance(saver, MemorySaver)