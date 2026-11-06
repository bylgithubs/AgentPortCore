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
        assert "[EMAIL]" in result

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
    @pytest.mark.asyncio
    async def test_get_completed_tasks_empty(self):
        store = TaskProgressStore()
        assert await store.get_completed_tasks("thread_1") == []

    @pytest.mark.asyncio
    async def test_get_task_progress_not_found(self):
        store = TaskProgressStore()
        assert await store.get_task_progress("thread_1", "t1") is None

    @pytest.mark.asyncio
    async def test_list_task_results_empty(self):
        store = TaskProgressStore()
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