from __future__ import annotations

import pytest
from agentportcore.engine.domain.entities.agent import AgentConfigInstance, AgentManifest
from agentportcore.engine.domain.entities.context import BaseContext, configurable
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession
from agentportcore.engine.domain.entities.execution_mode import (
    DEFAULT_MODE_CONFIGS,
    ExecutionMode,
    ExecutionModeConfig,
    get_default_config,
)
from agentportcore.engine.domain.entities.share import SharePolicy, ShareScope


class TestExecutionMode:
    def test_five_modes_exist(self):
        assert len(list(ExecutionMode)) == 5
        assert ExecutionMode.ISOLATED.value == "isolated"
        assert ExecutionMode.COLLABORATIVE.value == "collaborative"
        assert ExecutionMode.FEDERATED.value == "federated"
        assert ExecutionMode.HANDOFF.value == "handoff"
        assert ExecutionMode.CONDITIONAL.value == "conditional"

    def test_default_configs(self):
        assert len(DEFAULT_MODE_CONFIGS) == 5
        iso = get_default_config(ExecutionMode.ISOLATED)
        assert iso.needs_isolated_sandbox is True
        assert "present_artifacts" in iso.blocked_tools
        collab = get_default_config(ExecutionMode.COLLABORATIVE)
        assert collab.needs_blackboard is True


class TestBaseContext:
    def test_configurable_items(self):
        items = BaseContext.configurable_items()
        keys = {i["key"] for i in items}
        assert "system_prompt" in keys
        assert "temperature" in keys
        assert "tool_approval_mode" in keys

    def test_merge_overrides(self):
        ctx = BaseContext(system_prompt="默认提示", temperature=0.7)
        merged = ctx.merge_overrides({"temperature": 0.9, "max_tokens": 2048})
        assert merged.temperature == 0.9
        assert merged.max_tokens == 2048
        assert merged.system_prompt == "默认提示"

    def test_filter_by_role_admin(self):
        ctx = BaseContext(max_tokens=4096)
        filtered = ctx.filter_by_role("admin")
        assert filtered.max_tokens == 4096

    def test_filter_by_role_user_hides_admin_field(self):
        ctx = BaseContext(max_tokens=4096)
        filtered = ctx.filter_by_role("user")
        assert filtered.max_tokens is None


class TestSharePolicy:
    def test_private_visible_to_owner(self):
        p = SharePolicy(scope=ShareScope.PRIVATE, allowed_user_ids=["u1"])
        assert p.is_visible_to("u1", "d1", "t1") is True
        assert p.is_visible_to("u2", "d1", "t1") is False

    def test_public_visible_to_all(self):
        p = SharePolicy(scope=ShareScope.PUBLIC)
        assert p.is_visible_to("any", "any", "any") is True

    def test_department_scope(self):
        p = SharePolicy(scope=ShareScope.DEPARTMENT, allowed_department_ids=["d1"])
        assert p.is_visible_to("u1", "d1", "t1") is True
        assert p.is_visible_to("u1", "d2", "t1") is False

    def test_builder_methods(self):
        p = SharePolicy(scope=ShareScope.PRIVATE)
        p2 = p.with_user("u1").with_user("u1").with_department("d1")
        assert "u1" in p2.allowed_user_ids
        assert "d1" in p2.allowed_department_ids


class TestAgentManifestEnhanced:
    def test_new_fields_exist(self):
        m = AgentManifest(slug="test", name="测试骨架")
        assert m.context_schema_slug is None
        assert m.default_config == {}
        assert m.supported_execution_modes == []
        assert m.is_subagent_capable is True


class TestAgentConfigInstance:
    def test_create_and_visibility(self):
        inst = AgentConfigInstance(manifest_slug="test", tenant_id="t1", owner_user_id="u1")
        assert inst.check_visible("u1", "d1", "t1") is True
        assert inst.check_visible("u2", "d1", "t1") is False

    def test_resolve_context(self):
        m = AgentManifest(slug="test", name="T", default_config={"temperature": 0.5})
        inst = AgentConfigInstance(
            manifest_slug="test", tenant_id="t1", owner_user_id="u1",
            config_overrides={"max_tokens": 1024},
        )
        ctx = inst.resolve_context(m)
        assert ctx.temperature == 0.5
        assert ctx.max_tokens == 1024

    def test_bump_version(self):
        inst = AgentConfigInstance(manifest_slug="test", tenant_id="t1", owner_user_id="u1")
        inst.bump_version()
        assert inst.version == "1.0.1"
        inst.bump_version()
        assert inst.version == "1.0.2"


class TestDagNodeEnhanced:
    def test_execution_mode_default(self):
        node = DagNode(node_id="n1", agent_slug="deep_research")
        assert node.execution_mode == ExecutionMode.COLLABORATIVE
        assert node.input_mapping == {}
        assert node.output_key is None

    def test_resolved_mode_config(self):
        node = DagNode(node_id="n1", agent_slug="x", execution_mode=ExecutionMode.ISOLATED)
        cfg = node.resolved_mode_config
        assert cfg.needs_isolated_sandbox is True

    def test_thread_id_field(self):
        node = DagNode(node_id="n1", agent_slug="x")
        node.thread_id = "thread-123"
        assert node.thread_id == "thread-123"

    def test_condition_expr(self):
        node = DagNode(
            node_id="n1", agent_slug="x", execution_mode=ExecutionMode.CONDITIONAL,
            condition_expr="input['score'] > 0.5",
        )
        assert node.execution_mode == ExecutionMode.CONDITIONAL
        assert node.condition_expr is not None


class TestDagSession:
    def test_lifecycle(self):
        plan = DagPlan(nodes=[DagNode(node_id="n1", agent_slug="a"), DagNode(node_id="n2", agent_slug="b")])
        session = DagSession(dag_thread_id="t1", dag_plan=plan)
        assert session.status == "dag_running"
        assert not session.is_complete()
        session.status = "dag_completed"
        assert session.is_complete()
        assert session.all_waves_done({"n1", "n2"})
        assert not session.all_waves_done({"n1"})


class TestEffectiveMaxSubagentDepth:
    def test_no_override_uses_manifest(self):
        m = AgentManifest(slug="A", name="A", max_subagent_depth=2)
        inst = m.derive_instance(tenant_id="t", owner_user_id="u")
        assert inst.effective_max_subagent_depth(m) == 2

    def test_override_smaller_is_respected(self):
        m = AgentManifest(slug="A", name="A", max_subagent_depth=3)
        inst = m.derive_instance(tenant_id="t", owner_user_id="u", config_overrides={"max_subagent_depth": 1})
        assert inst.effective_max_subagent_depth(m) == 1

    def test_override_larger_is_capped(self):
        m = AgentManifest(slug="A", name="A", max_subagent_depth=1)
        inst = m.derive_instance(tenant_id="t", owner_user_id="u", config_overrides={"max_subagent_depth": 5})
        assert inst.effective_max_subagent_depth(m) == 1

    def test_override_zero_blocks_all_subagents(self):
        m = AgentManifest(slug="A", name="A", max_subagent_depth=3)
        inst = m.derive_instance(tenant_id="t", owner_user_id="u", config_overrides={"max_subagent_depth": 0})
        assert inst.effective_max_subagent_depth(m) == 0

    def test_non_int_override_ignored(self):
        m = AgentManifest(slug="A", name="A", max_subagent_depth=2)
        inst = m.derive_instance(tenant_id="t", owner_user_id="u", config_overrides={"max_subagent_depth": "not_an_int"})
        assert inst.effective_max_subagent_depth(m) == 2

    def test_subagent_instance_always_zero(self):
        m = AgentManifest(slug="A", name="A", max_subagent_depth=5)
        inst = m.derive_instance(tenant_id="t", owner_user_id="u", is_subagent=True)
        assert inst.effective_max_subagent_depth(m) == 0


class TestValidateWithRegistry:
    def test_references_existing_subagent(self):
        m_sub = AgentManifest(slug="HelperAgent", name="HelperAgent", max_subagent_depth=0, is_subagent_capable=True)
        m_main = AgentManifest(slug="MainAgent", name="MainAgent", max_subagent_depth=1, referenced_subagents=["HelperAgent"])

        class _FakeRegistry:
            def __init__(self, manifests):
                self._manifests = manifests

        reg = _FakeRegistry({"HelperAgent": m_sub, "MainAgent": m_main})
        assert m_main.validate_with_registry(reg) == []

    def test_references_nonexistent_subagent(self):
        m = AgentManifest(slug="MainAgent", name="MainAgent", max_subagent_depth=1, referenced_subagents=["GhostAgent"])

        class _FakeRegistry:
            _manifests = {}

        errors = m.validate_with_registry(_FakeRegistry())
        assert len(errors) >= 1
        assert "GhostAgent" in errors[0]

    def test_references_non_capable_subagent(self):
        m_sub = AgentManifest(slug="SubAgent", name="SubAgent", max_subagent_depth=0, is_subagent_capable=False)
        m_main = AgentManifest(slug="MainAgent", name="MainAgent", max_subagent_depth=1, referenced_subagents=["SubAgent"])

        class _FakeRegistry:
            def __init__(self, manifests):
                self._manifests = manifests

        reg = _FakeRegistry({"SubAgent": m_sub})
        errors = m_main.validate_with_registry(reg)
        assert any("is_subagent_capable" in e for e in errors)


class TestResolveContextThreeLayerMerge:
    def test_manifest_default_plus_instance_override(self):
        m = AgentManifest(
            slug="A",
            name="A",
            default_config={"temperature": 0.8, "max_tokens": 1024},
        )
        inst = m.derive_instance(
            tenant_id="t",
            owner_user_id="u",
            config_overrides={"temperature": 0.5},
        )
        ctx = inst.resolve_context(m)
        assert ctx.temperature == 0.5
        assert ctx.max_tokens == 1024

    def test_empty_default_empty_override(self):
        m = AgentManifest(slug="A", name="A")
        inst = m.derive_instance(tenant_id="t", owner_user_id="u")
        ctx = inst.resolve_context(m)
        from agentportcore.engine.domain.entities.context import BaseContext
        assert isinstance(ctx, BaseContext)
        assert ctx.temperature == 0.7

    def test_instance_override_new_key_not_in_default(self):
        m = AgentManifest(slug="A", name="A", default_config={"temperature": 0.9})
        inst = m.derive_instance(
            tenant_id="t", owner_user_id="u",
            config_overrides={"max_tokens": 2048},
        )
        ctx = inst.resolve_context(m)
        assert ctx.temperature == 0.9
        assert ctx.max_tokens == 2048


class TestContextRegistryHotswap:
    def test_auto_discover_no_duplicates(self):
        from agentportcore.engine.domain.entities.context import (
            BaseContext, ChatbotContext, SubAgentContext, context_registry,
        )
        context_registry.reload()
        initial = set(context_registry.list_all().keys())
        new = context_registry.auto_discover()
        assert set(initial) >= {"BaseContext", "ChatbotContext", "SubAgentContext"}
        for slug in new:
            assert slug not in initial

    def test_unregister_then_reload(self):
        from agentportcore.engine.domain.entities.context import context_registry
        context_registry.reload()
        context_registry.unregister("SubAgentContext")
        assert "SubAgentContext" not in context_registry.list_all()
        all_slugs = context_registry.reload()
        assert "SubAgentContext" in all_slugs
        assert "BaseContext" in all_slugs
        assert "ChatbotContext" in all_slugs


class TestMergeRuntime:
    def test_runtime_only_fields_merge_in(self):
        from agentportcore.engine.domain.entities.context import BaseContext
        ctx = BaseContext(system_prompt="hello")
        updated = ctx.merge_runtime({"uid": "u123", "run_id": "r456"})
        assert updated.uid == "u123"
        assert updated.run_id == "r456"
        assert updated.system_prompt == "hello"

    def test_merge_runtime_preserves_existing(self):
        from agentportcore.engine.domain.entities.context import BaseContext
        ctx = BaseContext(uid="existing", system_prompt="keep")
        updated = ctx.merge_runtime({"run_id": "new_run"})
        assert updated.uid == "existing"
        assert updated.run_id == "new_run"
        assert updated.system_prompt == "keep"


class TestJsonSafeSerialization:
    def test_datetime_converted_to_iso(self):
        from datetime import datetime
        from agentportcore.engine.domain.entities.context import _json_safe
        now = datetime(2026, 1, 15, 10, 30, 0)
        result = _json_safe({"ts": now})
        assert result["ts"] == "2026-01-15T10:30:00"

    def test_nested_dataclass_recursive(self):
        from agentportcore.engine.domain.entities.context import BaseContext, _json_safe
        from dataclasses import dataclass

        @dataclass
        class Inner:
            x: int
            y: str

        ctx = BaseContext(system_prompt="test", temperature=0.7)
        result = _json_safe(ctx)
        assert result["system_prompt"] == "test"
        assert result["temperature"] == 0.7
class TestSubagentExecutorDepthE2E:
    def test_depth_0_to_1_chatbot_max_1_allowed(self):
        import asyncio
        from agentportcore.engine.agents.registry import register_builtin_agents
        from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor

        register_builtin_agents()

        class _Run:
            run_type = "main"
            created_by_run_id = None
            agent_slug = "ChatbotAgent"
            id = "parent_run_depth0"

        class _Node:
            node_id = "dag_node_depth1"

        async def _runner():
            return await SubagentExecutor().execute_isolated(
                node=_Node(), parent_run=_Run(), parent_subagent_depth=0,
            )

        result = asyncio.run(_runner())
        assert result.status_code == 200, f"expected 200 ALLOWED, got {result.status_code}"
        assert result.succeeded is True

    def test_depth_1_to_2_chatbot_max_1_blocked(self):
        import asyncio
        from agentportcore.engine.agents.registry import register_builtin_agents
        from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor

        register_builtin_agents()

        class _Run:
            run_type = "main"
            created_by_run_id = None
            agent_slug = "ChatbotAgent"
            id = "parent_run_depth1"

        class _Node:
            node_id = "dag_node_depth2"

        async def _runner():
            return await SubagentExecutor().execute_isolated(
                node=_Node(), parent_run=_Run(), parent_subagent_depth=1,
            )

        result = asyncio.run(_runner())
        assert result.status_code == 403, f"expected 403 BLOCKED, got {result.status_code}"
        assert "depth" in result.error.lower() or "max_subagent_depth" in result.error.lower()

    def test_subagent_max_depth_0_blocks_any_nested(self):
        import asyncio
        from agentportcore.engine.agents.registry import register_builtin_agents
        from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor

        register_builtin_agents()

        class _Run:
            run_type = "main"
            created_by_run_id = None
            agent_slug = "SubAgent"
            id = "parent_run_subagent"

        class _Node:
            node_id = "dag_node_subagent_child"

        async def _runner():
            return await SubagentExecutor().execute_isolated(
                node=_Node(), parent_run=_Run(), parent_subagent_depth=0,
            )

        result = asyncio.run(_runner())
        assert result.status_code == 403

class TestTenantScope:
    def test_global_scope_with_empty_tenant_ok(self):
        from agentportcore.engine.domain.entities.agent import AgentConfigInstance, AgentManifest

        m = AgentManifest(slug="G1", name="Global Agent", scope="global")
        inst = AgentConfigInstance(manifest_slug="G1", tenant_id="", owner_user_id="u1")
        assert inst.validate_tenant_scope(m) == []

    def test_global_scope_with_tenant_warns(self):
        from agentportcore.engine.domain.entities.agent import AgentConfigInstance, AgentManifest

        m = AgentManifest(slug="G2", name="Global Agent", scope="global")
        inst = AgentConfigInstance(manifest_slug="G2", tenant_id="tenant_A", owner_user_id="u1")
        errs = inst.validate_tenant_scope(m)
        assert len(errs) == 1
        assert "global-scoped" in errs[0]

    def test_tenant_scope_with_empty_tenant_warns(self):
        from agentportcore.engine.domain.entities.agent import AgentConfigInstance, AgentManifest

        m = AgentManifest(slug="T1", name="Tenant Agent", scope="tenant")
        inst = AgentConfigInstance(manifest_slug="T1", tenant_id="", owner_user_id="u1")
        errs = inst.validate_tenant_scope(m)
        assert len(errs) == 1
        assert "tenant-scoped" in errs[0]

    def test_tenant_scope_with_tenant_ok(self):
        from agentportcore.engine.domain.entities.agent import AgentConfigInstance, AgentManifest

        m = AgentManifest(slug="T2", name="Tenant Agent", scope="tenant")
        inst = AgentConfigInstance(manifest_slug="T2", tenant_id="tenant_A", owner_user_id="u1")
        assert inst.validate_tenant_scope(m) == []

    def test_manifest_validate_rejects_invalid_scope(self):
        from agentportcore.engine.domain.entities.agent import AgentManifest

        m = AgentManifest(slug="X1", name="Bad Agent", scope="enterprise")
        errs = m.validate()
        assert any("scope" in e for e in errs)

    def test_register_builtin_agents_defaults_to_global_scope(self):
        import sys; sys.path.insert(0, 'engine/src')
        from agentportcore.engine.agents.registry import register_builtin_agents, agent_registry

        register_builtin_agents()
        cb = agent_registry._manifests.get("ChatbotAgent")
        assert cb.scope == "global"
        sa = agent_registry._manifests.get("SubAgent")
        assert sa.scope == "global"
