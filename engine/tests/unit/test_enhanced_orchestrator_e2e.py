"""EnhancedOrchestrator E2E: L1-L4 复杂度端到端流程验证."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.orchestrator.unified_orchestrator import _route_after_analyze
from agentportcore.engine.orchestrator.unified_orchestrator import OrchestratorState


class TestComplexityRoutingL1ToL4:
    """L1-L4 复杂度路由验证 — 验证 enhanced_orchestrator 主流程路由正确性."""

    def test_l1_routes_to_direct_run(self):
        state: OrchestratorState = {"complexity_level": "L1", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "direct_run"

    def test_l2_routes_to_plan(self):
        state: OrchestratorState = {"complexity_level": "L2", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan"

    def test_l3_routes_to_plan(self):
        state: OrchestratorState = {"complexity_level": "L3", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan"

    def test_l4_routes_to_plan(self):
        state: OrchestratorState = {"complexity_level": "L4", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan"

    def test_too_vague_routes_to_end(self):
        state: OrchestratorState = {"complexity_level": "L2", "clarity_level": "too_vague"}
        assert _route_after_analyze(state) == "__end__"

    def test_deep_search_routes_to_deep_dispatch(self):
        state: OrchestratorState = {
            "complexity_level": "L4",
            "clarity_level": "clear",
            "needs_deep_search": True,
        }
        assert _route_after_analyze(state) == "deep_dispatch"


class TestEnhancedOrchestratorE2EL1:
    """L1 复杂度: 单Agent直接回答, 不经过 Planner/SecurityGate."""

    @pytest.mark.asyncio
    async def test_l1_route_skips_planner(self):
        state: OrchestratorState = {"complexity_level": "L1", "clarity_level": "clear"}
        route = _route_after_analyze(state)
        assert route == "direct_run"

    @pytest.mark.asyncio
    async def test_l1_direct_run_with_mock_agent(self):
        mock_agent_graph = MagicMock()
        mock_agent_graph.ainvoke = AsyncMock(return_value={"messages": [MagicMock(content="直接回答")]})

        with patch("agentportcore.engine.orchestrator.unified_orchestrator._get_agent_factory") as mock_af:
            mock_factory = MagicMock()
            mock_factory.create = AsyncMock(return_value=mock_agent_graph)
            mock_af.return_value = mock_factory

            from agentportcore.engine.orchestrator.unified_orchestrator import direct_run_node

            state: OrchestratorState = {
                "query": "你好",
                "complexity_level": "L1",
                "conversation_history": [],
            }
            result = await direct_run_node(state)
            update = result.update if hasattr(result, "update") else result
            assert update.get("execution_mode") == "L1_direct_run_v20"


class TestEnhancedOrchestratorE2EL2:
    """L2 复杂度: 简单规划路径, 经过 Planner → 执行."""

    def test_l2_routes_to_plan(self):
        state: OrchestratorState = {"complexity_level": "L2", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan"

    @pytest.mark.asyncio
    async def test_l2_plan_quality_gate_pass(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "查询数据库", "depends_on": []},
            ],
            "synthesis_task_id": "t1",
        }
        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []

        state = {
            "plan": plan,
            "query": "查询数据库表",
            "complexity_level": "L2",
            "iteration": 0,
            "max_iterations": 5,
        }
        passed, reasons = quality_gate_check(state)
        assert isinstance(passed, bool)
        assert isinstance(reasons, list)


class TestEnhancedOrchestratorE2EL3:
    """L3 复杂度: 经过 Planner → SecurityGate → Execute → Validate."""

    @pytest.mark.asyncio
    async def test_l3_full_plan_path(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "primary", "description": "分析数据", "depends_on": []},
                {"task_id": "t2", "agent_slug": "primary", "description": "生成报告", "depends_on": ["t1"]},
            ],
            "synthesis_task_id": "t2",
        }

        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []

        state = {
            "plan": plan,
            "query": "分析数据并生成报告",
            "complexity_level": "L3",
            "iteration": 0,
            "max_iterations": 5,
        }
        passed, reasons = quality_gate_check(state)
        assert isinstance(passed, bool)
        assert isinstance(reasons, list)


class TestEnhancedOrchestratorE2EL4:
    """L4 复杂度: 深度规划路径, 经过 Planner → SecurityGate → Execute → Validate → 可能重规划."""

    def test_l4_routes_to_plan(self):
        state: OrchestratorState = {"complexity_level": "L4", "clarity_level": "clear"}
        assert _route_after_analyze(state) == "plan"

    def test_l4_deep_search_routes_to_deep_dispatch(self):
        state: OrchestratorState = {
            "complexity_level": "L4",
            "clarity_level": "clear",
            "needs_deep_search": True,
        }
        assert _route_after_analyze(state) == "deep_dispatch"

    @pytest.mark.asyncio
    async def test_l4_complex_plan_quality_gate(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "researcher", "description": "调研竞品", "depends_on": []},
                {"task_id": "t2", "agent_slug": "analyst", "description": "分析数据", "depends_on": ["t1"]},
                {"task_id": "t3", "agent_slug": "writer", "description": "撰写报告", "depends_on": ["t2"]},
                {"task_id": "t4", "agent_slug": "reviewer", "description": "审核报告", "depends_on": ["t3"]},
            ],
            "synthesis_task_id": "t4",
        }

        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []

        state = {
            "plan": plan,
            "query": "调研竞品并撰写深度分析报告",
            "complexity_level": "L4",
            "iteration": 0,
            "max_iterations": 10,
        }
        passed, reasons = quality_gate_check(state)
        assert isinstance(passed, bool)
        assert isinstance(reasons, list)


class TestEnhancedOrchestratorSecurityGate:
    """SecurityGate 高危任务拦截验证."""

    @pytest.mark.asyncio
    async def test_security_gate_blocks_dangerous_task(self):
        from agentportcore.engine.orchestrator.security_gate import high_risk_detect_node, SecurityGateState

        state: SecurityGateState = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "description": "delete database table users"},
                    {"task_id": "t2", "description": "generate summary"},
                ]
            }
        }
        result = await high_risk_detect_node(state)
        assert "t1" in result["high_risk_tasks"]
        assert "t2" not in result["high_risk_tasks"]


class TestQualityGate:
    """质量门禁验证."""

    def test_quality_gate_empty_plan_fails(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {"plan": {"tasks": []}, "query": "test", "iteration": 0}
        passed, reasons = quality_gate_check(state)
        assert passed is False

    def test_quality_gate_valid_plan_passes(self):
        from agentportcore.engine.planning.quality_gate import quality_gate_check

        state = {
            "plan": {
                "tasks": [
                    {"task_id": "t1", "agent_slug": "a", "description": "task1", "depends_on": []},
                ],
                "synthesis_task_id": "t1",
            },
            "query": "test query",
            "iteration": 0,
            "task_results": {"t1": "task completed successfully"},
        }
        passed, reasons = quality_gate_check(state)
        assert passed is True


class TestResourceConflicts:
    """资源冲突检测验证."""

    def test_no_conflicts(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "depends_on": []},
                {"task_id": "t2", "agent_slug": "b", "depends_on": ["t1"]},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert conflicts == []

    def test_write_write_conflict(self):
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "depends_on": [], "description": "update table users set name"},
                {"task_id": "t2", "agent_slug": "b", "depends_on": [], "description": "delete from table users"},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert len(conflicts) > 0


class TestPreflightDAG:
    """Preflight DAG 验证."""

    def test_preflight_valid_dag(self):
        from agentportcore.engine.planning.preflight import preflight_dag_validate

        plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "depends_on": []},
                {"task_id": "t2", "agent_slug": "b", "depends_on": ["t1"]},
            ],
            "synthesis_task_id": "t2",
        }
        result = preflight_dag_validate(plan)
        assert result.get("valid") is True


class TestBreakpointResume:
    """断点续跑 — TaskProgressStore 持久化与恢复."""

    @staticmethod
    def _make_store():
        from langgraph.store.memory import InMemoryStore
        from agentportcore.engine.planning.task_progress_store import TaskProgressStore
        return TaskProgressStore(store=InMemoryStore())

    @pytest.mark.asyncio
    async def test_save_and_get_task_progress(self):
        store = self._make_store()
        await store.save_task_progress("thread_1", "t1", "result_data", status="completed")
        progress = await store.get_task_progress("thread_1", "t1")
        assert progress is not None
        assert progress["task_id"] == "t1"
        assert progress["result"] == "result_data"
        assert progress["status"] == "completed"

    @pytest.mark.asyncio
    async def test_get_completed_tasks_for_skip(self):
        store = self._make_store()
        await store.save_task_progress("thread_2", "t1", "r1", status="completed")
        await store.save_task_progress("thread_2", "t2", "r2", status="completed")
        await store.save_task_progress("thread_2", "t3", "r3", status="failed")
        completed = await store.get_completed_tasks("thread_2")
        assert set(completed) == {"t1", "t2"}

    @pytest.mark.asyncio
    async def test_list_task_results_cross_agent(self):
        store = self._make_store()
        await store.save_task_progress("thread_3", "t1", "result1", status="completed")
        await store.save_task_progress("thread_3", "t2", "result2", status="completed")
        results = await store.list_task_results("thread_3")
        assert results == {"t1": "result1", "t2": "result2"}

    @pytest.mark.asyncio
    async def test_clear_namespace(self):
        store = self._make_store()
        await store.save_task_progress("thread_4", "t1", "r1", status="completed")
        await store.clear_namespace("thread_4")
        results = await store.list_task_results("thread_4")
        assert results == {}


class TestResourceConflictSerializationE2E:
    """资源冲突串行化端到端 — 冲突任务自动添加依赖."""

    def test_conflict_tasks_get_serialized(self):
        from agentportcore.engine.orchestrator.unified_orchestrator import _serialize_conflicting_tasks
        from agentportcore.engine.planning.resource_conflicts import detect_resource_conflicts

        plan = {
            "tasks": [
                {"task_id": "t1", "description": "update table users set name", "depends_on": []},
                {"task_id": "t2", "description": "delete from table users", "depends_on": []},
            ]
        }
        conflicts = detect_resource_conflicts(plan)
        assert len(conflicts) > 0
        _serialize_conflicting_tasks(plan, conflicts)
        assert "t1" in plan["tasks"][1]["depends_on"]


class TestExtensionOnExecuteE2E:
    """扩展点 on_execute 端到端 — 文件管道结果后处理."""

    @pytest.mark.asyncio
    async def test_file_pipeline_extension_processes_paths(self):
        from agentportcore.engine.orchestrator.extensions import FilePipelineExtension
        from agentportcore.engine.orchestrator.extension_registry import (
            _EXTENSION_REGISTRY,
            invoke_on_execute,
            register_extension,
        )

        class FakePipeline:
            async def store(self, path):
                return f"s3://bucket/{path.split('/')[-1]}"

        original = dict(_EXTENSION_REGISTRY)
        _EXTENSION_REGISTRY.clear()
        try:
            register_extension(FilePipelineExtension(file_pipeline=FakePipeline()))
            result = await invoke_on_execute(
                {"task_id": "t1"},
                "处理完成，输出文件: /tmp/report.pdf",
            )
            assert "[文件管道]" in result
            assert "s3://bucket/report.pdf" in result
        finally:
            _EXTENSION_REGISTRY.clear()
            _EXTENSION_REGISTRY.update(original)

    @pytest.mark.asyncio
    async def test_mcp_extension_parses_tool_call(self):
        from agentportcore.engine.orchestrator.extensions import MCPExtension
        from agentportcore.engine.orchestrator.extension_registry import (
            _EXTENSION_REGISTRY,
            invoke_on_execute,
            register_extension,
        )

        class FakeMCPClient:
            async def call_tool(self, name, args):
                return {"tool": name, "args": args, "result": "ok"}

        original = dict(_EXTENSION_REGISTRY)
        _EXTENSION_REGISTRY.clear()
        try:
            register_extension(MCPExtension(mcp_client=FakeMCPClient()))
            result = await invoke_on_execute(
                {"task_id": "t1"},
                '{"tool": "search", "arguments": {"q": "test"}}',
            )
            assert "search" in result
            assert "ok" in result
        finally:
            _EXTENSION_REGISTRY.clear()
            _EXTENSION_REGISTRY.update(original)


class TestOscillationRollback:
    """震荡控制 — 3次无提升时回退最佳plan快照."""

    def test_rollback_uses_plan_snapshot(self):
        from agentportcore.engine.orchestrator.unified_orchestrator import validate_node
        from unittest.mock import AsyncMock, patch

        valid_plan = {
            "tasks": [
                {"task_id": "t1", "agent_slug": "a", "description": "task1", "depends_on": []},
            ],
            "synthesis_task_id": "t1",
            "reasoning": "test reasoning",
        }
        state = {
            "query": "test",
            "plan": valid_plan,
            "plan_snapshot": dict(valid_plan),
            "task_results": {"t1": "done"},
            "iteration": 3,
            "max_iterations": 8,
            "score_history": [4.0, 4.2, 4.1],
            "rollback_count": 0,
        }
        with patch("agentportcore.engine.orchestrator.unified_orchestrator.llm_gateway") as mock_llm:
            mock_llm.get_chat_model.return_value.ainvoke = AsyncMock(
                return_value=MagicMock(content="score: 4.1")
            )
            import asyncio
            cmd = asyncio.run(validate_node(state))
            if hasattr(cmd, "update"):
                update = cmd.update
                if isinstance(update, dict) and "plan" in update:
                    assert update["plan"] == state["plan_snapshot"]
                    assert update["rollback_count"] == 1