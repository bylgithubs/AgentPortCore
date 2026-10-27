from __future__ import annotations

import pytest
from agentportcore.engine.domain.dynamic.services.conditional_expr_engine import (
    ConditionalExpressionError,
    ConditionalExpressionEvaluator,
)
from agentportcore.engine.domain.dynamic.services.context_examples import (
    CodeReviewContext,
    DataAnalysisContext,
    DeepResearchContext,
)
from agentportcore.engine.domain.dynamic.services.execution_mode_validator import (
    ExecModeCombinationError,
    ExecutionModeValidator,
)
from agentportcore.engine.domain.dynamic.services.handoff_serializer import (
    HandOffContext,
    HandOffSerializer,
)
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode


class TestConditionalExpressionEvaluator:
    def test_simple_compare(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("x > 5", {"x": 7}) is True
        assert e.evaluate("x > 5", {"x": 3}) is False
        assert e.evaluate("x == 10", {"x": 10}) is True
        assert e.evaluate("x >= 5", {"x": 5}) is True

    def test_logic_ops(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("a and b", {"a": True, "b": True}) is True
        assert e.evaluate("a and b", {"a": True, "b": False}) is False
        assert e.evaluate("a or b", {"a": False, "b": True}) is True
        assert e.evaluate("not a", {"a": False}) is True

    def test_subscript(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("data['score'] > 0.5", {"data": {"score": 0.8}}) is True
        assert e.evaluate("items[0] > 10", {"items": [15, 20]}) is True

    def test_allowed_funcs(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("len(xs) > 2", {"xs": [1, 2, 3, 4]}) is True
        assert e.evaluate("abs(-5) == 5", {}) is True
        assert e.evaluate("max(a, b) > 10", {"a": 3, "b": 15}) is True

    def test_in_not_in(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("'a' in xs", {"xs": ["a", "b"]}) is True
        assert e.evaluate("'z' not in xs", {"xs": ["a", "b"]}) is True

    def test_syntax_error(self):
        e = ConditionalExpressionEvaluator()
        with pytest.raises(ConditionalExpressionError):
            e.evaluate("x >", {"x": 1})

    def test_unknown_name(self):
        e = ConditionalExpressionEvaluator()
        with pytest.raises(ConditionalExpressionError):
            e.evaluate("secret_func()", {})

    def test_unsupported_call(self):
        e = ConditionalExpressionEvaluator()
        with pytest.raises(ConditionalExpressionError):
            e.evaluate("eval('1+1')", {})


class TestExecutionModeValidator:
    def test_valid_combinations(self):
        v = ExecutionModeValidator()
        v.validate(["isolated", "collaborative"])
        v.validate(["collaborative", "conditional"])
        v.validate(["handoff"])
        v.validate(["isolated", "conditional"])

    def test_mutually_exclusive(self):
        v = ExecutionModeValidator()
        for pair in [
            ["isolated", "federated"],
            ["isolated", "handoff"],
            ["collaborative", "federated"],
        ]:
            with pytest.raises(ExecModeCombinationError):
                v.validate(pair)

    def test_conditional_requires_base(self):
        v = ExecutionModeValidator()
        with pytest.raises(ExecModeCombinationError):
            v.validate(["conditional"])

    def test_handoff_requires_predecessor(self):
        v = ExecutionModeValidator()
        with pytest.raises(ExecModeCombinationError):
            v.validate_handoff(["handoff"], has_predecessor=False)
        v.validate_handoff(["handoff"], has_predecessor=True)

    def test_is_valid_boolean(self):
        v = ExecutionModeValidator()
        assert v.is_valid(["isolated", "collaborative"]) is True
        assert v.is_valid(["isolated", "federated"]) is False


class TestHandOffSerializer:
    def test_roundtrip(self):
        s = HandOffSerializer()
        h = HandOffContext(handoff_from="n1", agent_slug="test", context={"k": "v"})
        raw = s.serialize(h)
        restored = s.deserialize(raw)
        assert restored.handoff_from == "n1"
        assert restored.agent_slug == "test"
        assert restored.context == {"k": "v"}
        assert restored.handoff_id  # auto-generated

    def test_from_blackboard_snapshot(self):
        h = HandOffSerializer.from_blackboard_snapshot(
            handoff_from="n0",
            agent_slug="deep",
            snapshot={"query": "test", "result": 42},
            handoff_to="n1",
            metadata={"reason": "need subagent"},
        )
        assert h.handoff_from == "n0"
        assert h.handoff_to == "n1"
        assert h.context["result"] == 42

    def test_invalid_json(self):
        s = HandOffSerializer()
        with pytest.raises(ValueError):
            s.deserialize("not json")


class TestContextExamples:
    def test_deep_research_defaults(self):
        ctx = DeepResearchContext()
        assert ctx.research_depth == 3
        assert ctx.search_engine == "google"
        assert ctx.max_sources == 10
        assert ctx.fact_check_enabled is True

    def test_merge_overrides(self):
        ctx = DeepResearchContext()
        merged = ctx.merge_overrides({"research_depth": 5, "search_engine": "bing"})
        assert merged.research_depth == 5
        assert merged.search_engine == "bing"
        assert ctx.research_depth == 3  # original unchanged

    def test_code_review(self):
        ctx = CodeReviewContext()
        assert ctx.review_strictness == "normal"
        assert ctx.focus_areas == ["security", "performance", "readability"]

    def test_data_analysis(self):
        ctx = DataAnalysisContext()
        assert ctx.statistical_method == "descriptive"


class TestBlackboardSnapshotMethods:
    def test_export_empty_when_no_run(self):
        from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

        bb = ExecutionBlackboard()
        assert bb.export_for_isolated_node() == {}

    def test_export_selected_keys(self):
        from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

        bb = ExecutionBlackboard()
        bb.write(run_id="r1", key="query", value="test", writer="user")
        bb.write(run_id="r1", key="sensitive", value="secret", writer="user")
        snap = bb.export_for_isolated_node(run_id="r1", selected_keys=["query"])
        assert snap == {"query": "test"}
        assert "sensitive" not in snap

    def test_import_roundtrip(self):
        from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

        bb = ExecutionBlackboard()
        bb.write(run_id="child", key="sub_result", value={"ok": True}, writer="child")
        bb.import_from_isolated_node(run_id="parent", source_run_id="child")
        imported = bb.read(run_id="parent", key="isolated_sub_result")
        assert imported == {"ok": True}


class TestDagExecutorV2Conditional:
    def test_conditional_skipped(self):
        from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import DagExecutorV2

        plan = DagPlan(nodes=[
            DagNode(node_id="n1", agent_slug="a", execution_mode=ExecutionMode.CONDITIONAL, condition_expr="score > 0.5"),
            DagNode(node_id="n2", agent_slug="b", execution_mode=ExecutionMode.CONDITIONAL, condition_expr="score > 0.5"),
        ])
        session = DagSession(dag_thread_id="t1", dag_plan=plan)
        exec_v2 = DagExecutorV2()

        import asyncio

        async def run():
            await exec_v2.execute_wave(plan.nodes, session, context={"score": 0.3})

        asyncio.run(run())
        assert plan.nodes[0].status == "skipped"
        assert plan.nodes[1].status == "skipped"

class TestConditionalExpressionEvaluatorInAndSubscript:
    def test_in_container(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("'apple' in fruits", {"fruits": ["apple", "banana"]}) is True
        assert e.evaluate("'cherry' in fruits", {"fruits": ["apple", "banana"]}) is False

    def test_not_in_container(self):
        e = ConditionalExpressionEvaluator()
        assert e.evaluate("'x' not in items", {"items": ["a", "b"]}) is True

    def test_dict_subscript(self):
        e = ConditionalExpressionEvaluator()
        result = e.evaluate("config['threshold'] > 0.5", {"config": {"threshold": 0.8}})
        assert result is True

    def test_list_subscript(self):
        e = ConditionalExpressionEvaluator()
        result = e.evaluate("scores[0] > 50", {"scores": [80, 30, 40]})
        assert result is True


class TestHandOffSchemaVersion:
    def test_default_schema_version(self):
        h = HandOffContext(handoff_from="n1", agent_slug="a")
        assert h.schema_version == "v1"

    def test_roundtrip_preserves_version(self):
        s = HandOffSerializer()
        h = HandOffContext(handoff_from="n1", agent_slug="a")
        raw = s.serialize(h)
        restored = s.deserialize(raw)
        assert restored.schema_version == "v1"

    def test_deserialize_legacy_no_version(self):
        legacy = '{"handoff_from": "n1", "agent_slug": "a", "context": {}}'
        h = HandOffSerializer().deserialize(legacy)
        assert h.schema_version == "v1"

    def test_deserialize_mismatch_warns(self):
        import warnings

        s = HandOffSerializer()
        h = HandOffContext(handoff_from="n1", agent_slug="a", schema_version="v2")
        raw = s.serialize(h)
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            restored = s.deserialize(raw)
            assert restored.schema_version == "v2"
            assert len(w) == 1
            assert "version mismatch" in str(w[0].message)


class TestBlackboardSnapshotSizeLimit:
    def test_normal_snapshot_allowed(self):
        from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

        bb = ExecutionBlackboard()
        bb.write(run_id="r1", key="k", value="v", writer="t")
        snap = bb.export_for_isolated_node(run_id="r1")
        assert snap["k"] == "v"

    def test_oversized_snapshot_raises(self):
        from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

        bb = ExecutionBlackboard()
        big = "x" * (ExecutionBlackboard.MAX_SNAPSHOT_BYTES + 1024)
        bb.write(run_id="r1", key="payload", value=big, writer="t")
        with pytest.raises(ValueError, match="snapshot too large"):
            bb.export_for_isolated_node(run_id="r1")

    def test_oversized_can_be_narrowed(self):
        from agentportcore.engine.domain.dynamic.services.blackboard import ExecutionBlackboard

        bb = ExecutionBlackboard()
        big = "x" * (ExecutionBlackboard.MAX_SNAPSHOT_BYTES + 1024)
        bb.write(run_id="r1", key="big", value=big, writer="t")
        bb.write(run_id="r1", key="small", value="ok", writer="t")
        snap = bb.export_for_isolated_node(run_id="r1", selected_keys=["small"])
        assert snap == {"small": "ok"}


class TestAgentConfigVersionOCC:
    def test_conflict_raises(self):
        import asyncio
        from agentportcore.engine.domain.ports.agent_config_instance import AgentConfigVersionConflictError
        from agentportcore.engine.infrastructure.repo.in_memory_agent_config_instance_repo import (
            InMemoryAgentConfigInstanceRepo,
        )

        async def run():
            repo = InMemoryAgentConfigInstanceRepo()
            await repo.create(
                manifest_slug="m1", tenant_id="t", owner_user_id="u", config_overrides={}
            )
            inst = (await repo.find_by_manifest("m1"))[0]
            with pytest.raises(AgentConfigVersionConflictError):
                await repo.update_config(inst.instance_id, config_overrides={"k": "v"}, expected_version="9.9.9")

        asyncio.run(run())

    def test_matching_version_succeeds(self):
        import asyncio
        from agentportcore.engine.infrastructure.repo.in_memory_agent_config_instance_repo import (
            InMemoryAgentConfigInstanceRepo,
        )

        async def run():
            repo = InMemoryAgentConfigInstanceRepo()
            await repo.create(
                manifest_slug="m1", tenant_id="t", owner_user_id="u", config_overrides={}
            )
            inst = (await repo.find_by_manifest("m1"))[0]
            updated = await repo.update_config(
                inst.instance_id, config_overrides={"k": "v"}, expected_version=inst.version
            )
            assert updated.config_overrides == {"k": "v"}

        asyncio.run(run())

    def test_async_repo_occ(self):
        import asyncio

        from agentportcore.engine.domain.ports.agent_config_instance import AgentConfigVersionConflictError
        from agentportcore.engine.infrastructure.postgres.agent_config_instance_repository import (
            PostgresAgentConfigInstanceRepo,
        )

        repo = PostgresAgentConfigInstanceRepo(auto_fallback=True)

        async def run():
            created = await repo.create(
                manifest_slug="m2", tenant_id="t", owner_user_id="u", config_overrides={}
            )
            with pytest.raises(AgentConfigVersionConflictError):
                await repo.update_config(
                    created.instance_id,
                    config_overrides={"k": "v"},
                    expected_version="9.9.9",
                )

        asyncio.run(run())


class TestHandOffSerializerStrict:
    def test_from_dict_strict_mismatch_raises(self):
        from agentportcore.engine.domain.dynamic.services.handoff_serializer import HandOffContext
        import pytest

        with pytest.raises(ValueError, match='schema version mismatch'):
            HandOffContext.from_dict(
                {'schema_version': 'v99', 'handoff_from': 'a', 'agent_slug': 'b'},
                strict=True,
            )

    def test_from_dict_non_strict_mismatch_warns(self):
        from agentportcore.engine.domain.dynamic.services.handoff_serializer import HandOffContext
        import warnings

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter('always')
            ctx = HandOffContext.from_dict(
                {'schema_version': 'v99', 'handoff_from': 'a', 'agent_slug': 'b'},
                strict=False,
            )
            assert len(w) == 1
            assert 'version mismatch' in str(w[0].message)
        assert ctx.schema_version == 'v99'
        assert ctx.handoff_from == 'a'

    def test_from_dict_default_strict_false(self):
        from agentportcore.engine.domain.dynamic.services.handoff_serializer import HandOffContext
        import warnings

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter('always')
            ctx = HandOffContext.from_dict(
                {'schema_version': 'v99', 'handoff_from': 'a', 'agent_slug': 'b'},
            )
            assert len(w) == 1
        assert ctx.schema_version == 'v99'

    def test_from_dict_matching_version_no_warning(self):
        from agentportcore.engine.domain.dynamic.services.handoff_serializer import HandOffContext, HANDOFF_SCHEMA_VERSION
        import warnings

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter('always')
            ctx = HandOffContext.from_dict(
                {'schema_version': HANDOFF_SCHEMA_VERSION, 'handoff_from': 'f', 'agent_slug': 'a'},
                strict=True,
            )
            assert len(w) == 0
        assert ctx.schema_version == HANDOFF_SCHEMA_VERSION

