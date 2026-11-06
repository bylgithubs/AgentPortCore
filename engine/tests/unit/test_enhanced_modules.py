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
        svc = PlanMemoryService.from_config(retriever=retriever)
        assert svc.min_similarity == 0.55
        assert svc.top_k == 5