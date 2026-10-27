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
