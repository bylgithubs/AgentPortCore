from __future__ import annotations

import pytest

from agentportcore.engine.domain.dynamic.services.execution_mode_validator import (
    ExecModeCombinationError,
    ExecutionModeValidator,
)
from agentportcore.engine.domain.dynamic.services.federation_router import (
    EngineEndpoint,
    FederationRouter,
)


class TestFederationRouterFallback:
    """事项 3: FederationRouter 无健康 endpoint 降级路径"""

    @pytest.mark.asyncio
    async def test_no_endpoint_returns_none(self):
        fr = FederationRouter()
        ep = fr.route_node(node_id="n1", agent_slug="unknown")
        assert ep is None

    @pytest.mark.asyncio
    async def test_httpx_call_with_unreachable_fails_gracefully(self):
        fr = FederationRouter()
        fr._endpoints["eng-unreachable"] = EngineEndpoint(
            engine_id="eng-unreachable",
            base_url="http://127.0.0.1:1",
            engine_type="general",
            healthy=True,
            weight=1.0,
        )
        ep = fr.route_node(node_id="n1", agent_slug="test")
        assert ep is not None
        result = await fr.httpx_call_with_retry(
            endpoint=ep,
            payload={"node_id": "n1", "task": "ping"},
            max_retries=1,
            timeout_s=1.5,
            node_id="n1",
        )
        assert result["status"] == "failed"
        assert "eng-unreachable" in result["federated_to"]
        assert len(result.get("error", "")) > 0

    @pytest.mark.asyncio
    async def test_router_concurrent_release(self):
        fr = FederationRouter()
        fr._endpoints["eng1"] = EngineEndpoint(
            engine_id="eng1",
            base_url="http://localhost:9999",
            engine_type="general",
            healthy=True,
            weight=1.0,
        )
        fr.release("eng1")
        fr.release("nonexistent_engine")
        assert True  # release never raises


class TestExecutionModeValidatorIntegration:
    """事项 1: 混合 ExecutionMode 校验"""

    def test_mixed_isolated_collaborative_ok(self):
        v = ExecutionModeValidator()
        assert v.is_valid(["isolated", "collaborative"]) is True

    def test_isolated_cannot_mix_federated(self):
        v = ExecutionModeValidator()
        assert v.is_valid(["isolated", "federated"]) is False

    def test_conditional_with_base_mode_ok(self):
        v = ExecutionModeValidator()
        assert v.is_valid(["conditional", "isolated"]) is True
        assert v.is_valid(["conditional", "collaborative"]) is True

    def test_conditional_alone_rejected(self):
        v = ExecutionModeValidator()
        assert v.is_valid(["conditional"]) is False

    def test_handoff_alone_accepted(self):
        v = ExecutionModeValidator()
        assert v.is_valid(["handoff"]) is True  # handoff validates predecessor at runtime

    def test_handoff_with_predecessor_ok(self):
        v = ExecutionModeValidator()
        try:
            v.validate_handoff(["handoff"], has_predecessor=True)
        except ExecModeCombinationError:
            pytest.fail("handoff with predecessor should pass")

    def test_handoff_no_predecessor_rejected(self):
        v = ExecutionModeValidator()
        with pytest.raises(ExecModeCombinationError):
            v.validate_handoff(["handoff"], has_predecessor=False)


class TestCollaborationPortFederatedDelegation:
    """事项 6: CollaborationPortImpl 委托 FederationRouter"""

    @pytest.mark.asyncio
    async def test_execute_federated_no_endpoint_fallback(self):
        from agentportcore.engine.domain.dynamic.services.port_group_impl import CollaborationPortImpl

        fr = FederationRouter()

        class FakeNode:
            node_id = "node-1"
            agent_slug = "unknown-agent"
            execution_mode = None
            status = "pending"
            prompt = "test task"
            description = ""

        class FakeSession:
            dag_thread_id = "thread-1"
            parent_run_id = None
            replan_round = 0

        class FakeCollab:
            pass

        class FakeBlackboard:
            pass

        class FakeDAO:
            pass

        import types
        async def fake_execute_wave(self_inner, nodes, session, context):
            return {"status": "completed"}

        port = CollaborationPortImpl(
            federation_router=fr,
            collaboration=FakeCollab(),
            blackboard=FakeBlackboard(),
            deep_agents_orchestrator=FakeDAO(),
        )

        class _FakeExecutor:
            async def execute_wave(self, nodes, session, context):
                return {"status": "completed"}

        async def _fake_get_executor(self_inner):
            return _FakeExecutor()

        port._get_executor_v2 = types.MethodType(_fake_get_executor, port)

        result = await port.execute_federated(
            node=FakeNode(),
            session=FakeSession(),
            context={},
        )
        assert result["mode"] == "federated"
        assert result["fallback"] == "local_no_endpoint"
        assert "node_id" in result


class TestRunRepositoryFieldMapping:
    """事项 8: Run 实体关联字段映射"""

    def test_run_entity_has_correlation_fields(self):
        from agentportcore.engine.domain.entities.run import Run
        import dataclasses
        fields = {f.name for f in dataclasses.fields(Run)}
        assert "created_by_run_id" in fields, f"missing created_by_run_id, have: {sorted(fields)}"
        assert "subagent_thread_relation_id" in fields
