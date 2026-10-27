from __future__ import annotations

import pytest
from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import (
    DagPlanBuilderV2,
    ExecutionModeAssigner,
)
from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor
from agentportcore.engine.domain.entities.agent import AgentManifest
from agentportcore.engine.domain.entities.dag import DagNode
from agentportcore.engine.domain.entities.execution_mode import ExecutionMode


class FakeRun:
    def __init__(self, conversation_thread_id: str | None = None, run_type: str | None = None, created_by_run_id: str | None = None):
        self.id = conversation_thread_id or "run-1"
        self.conversation_thread_id = conversation_thread_id
        self.run_type = run_type
        self.created_by_run_id = created_by_run_id


class TestSubagentExecutor:
    def test_compute_child_thread_id_deterministic(self):
        tid1 = SubagentExecutor.compute_child_thread_id("parent-1", "node-a")
        tid2 = SubagentExecutor.compute_child_thread_id("parent-1", "node-a")
        assert tid1 == tid2

    def test_compute_child_thread_id_different_inputs(self):
        tid1 = SubagentExecutor.compute_child_thread_id("parent-1", "node-a")
        tid2 = SubagentExecutor.compute_child_thread_id("parent-1", "node-b")
        assert tid1 != tid2

    def test_compute_child_thread_id_length(self):
        tid = SubagentExecutor.compute_child_thread_id("p", "n", "tc-123")
        assert len(tid) == 24

    def test_is_nested_subagent_run_type(self):
        run = FakeRun(run_type="subagent")
        assert SubagentExecutor.is_nested_subagent(run) is True

    def test_is_nested_subagent_created_by(self):
        run = FakeRun(created_by_run_id="parent")
        assert SubagentExecutor.is_nested_subagent(run) is True

    def test_not_nested(self):
        run = FakeRun()
        assert SubagentExecutor.is_nested_subagent(run) is False

    def test_apply_tool_policy_blocklist(self):
        from agentportcore.engine.domain.entities.execution_mode import ExecutionModeConfig
        cfg = ExecutionModeConfig(mode=ExecutionMode.ISOLATED, tool_policy="blocklist", blocked_tools=["install_skill", "ask_user_question"])
        result = SubagentExecutor.apply_tool_policy(
            ["search_web", "install_skill", "ask_user_question", "read_file"],
            cfg,
        )
        assert result == ["search_web", "read_file"]

    def test_apply_tool_policy_allowlist(self):
        from agentportcore.engine.domain.entities.execution_mode import ExecutionModeConfig
        cfg = ExecutionModeConfig(mode=ExecutionMode.ISOLATED, tool_policy="allowlist", allowed_tools=["search_web"])
        result = SubagentExecutor.apply_tool_policy(
            ["search_web", "read_file", "install_skill"], cfg,
        )
        assert result == ["search_web"]

    def test_apply_tool_policy_inherit(self):
        from agentportcore.engine.domain.entities.execution_mode import ExecutionModeConfig
        cfg = ExecutionModeConfig(mode=ExecutionMode.COLLABORATIVE, tool_policy="inherit")
        tools = ["a", "b", "c"]
        result = SubagentExecutor.apply_tool_policy(tools, cfg)
        assert result == tools


class TestExecutionModeAssigner:
    def test_isolated_for_subagent_capable_with_deps(self):
        m = AgentManifest(
            slug="deep", name="深度研究",
            supported_execution_modes=[ExecutionMode.ISOLATED, ExecutionMode.COLLABORATIVE],
            is_subagent_capable=True,
        )
        nodes = [DagNode(node_id="n1", agent_slug="deep", depends_on=["n0"])]
        assigner = ExecutionModeAssigner()
        assigner.assign(nodes, {"deep": m})
        assert nodes[0].execution_mode == ExecutionMode.ISOLATED

    def test_collaborative_fallback(self):
        m = AgentManifest(slug="simple", name="简单Agent", supported_execution_modes=[])
        nodes = [DagNode(node_id="n1", agent_slug="simple")]
        assigner = ExecutionModeAssigner()
        assigner.assign(nodes, {"simple": m})
        assert nodes[0].execution_mode == ExecutionMode.COLLABORATIVE


class TestDagPlanBuilderV2:
    def test_auto_assign_modes(self):
        from agentportcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput
        bp = DagPlanBuilderV2()
        m1 = AgentManifest(slug="deep", name="深度", supported_execution_modes=[ExecutionMode.ISOLATED, ExecutionMode.COLLABORATIVE], is_subagent_capable=True)
        m2 = AgentManifest(slug="analyst", name="分析", supported_execution_modes=[ExecutionMode.COLLABORATIVE])
        plan = bp.build_with_modes(
            BuildPlanInput(query="q", primary_agent="deep", sub_agents=["analyst"]),
            {"deep": m1, "analyst": m2},
        )
        assert plan.node_count >= 2
        assert all(n.resolved_mode_config is not None for n in plan.nodes)


class TestAgentConfigInstanceRepo:
    def test_crud(self):
        import asyncio
        from agentportcore.engine.infrastructure.repo.in_memory_agent_config_instance_repo import (
            InMemoryAgentConfigInstanceRepo,
        )

        async def run():
            repo = InMemoryAgentConfigInstanceRepo()
            inst = await repo.create(
                manifest_slug="test", tenant_id="t1", owner_user_id="u1",
                config_overrides={"temperature": 0.9},
            )
            assert inst.instance_id is not None

            fetched = await repo.get(str(inst.instance_id))
            assert fetched is not None
            assert fetched.config_overrides == {"temperature": 0.9}

            updated = await repo.update_config(str(inst.instance_id), config_overrides={"max_tokens": 100})
            assert updated.config_overrides == {"temperature": 0.9, "max_tokens": 100}

            deleted = await repo.delete(str(inst.instance_id))
            assert deleted is True
            assert await repo.get(str(inst.instance_id)) is None

        asyncio.run(run())

    def test_list_visible(self):
        import asyncio
        from agentportcore.engine.domain.entities.share import SharePolicy, ShareScope
        from agentportcore.engine.infrastructure.repo.in_memory_agent_config_instance_repo import (
            InMemoryAgentConfigInstanceRepo,
        )

        async def run():
            repo = InMemoryAgentConfigInstanceRepo()
            await repo.create(manifest_slug="a", tenant_id="t1", owner_user_id="u1", config_overrides={})
            await repo.create(manifest_slug="b", tenant_id="t1", owner_user_id="u2", config_overrides={})
            await repo.create(
                manifest_slug="c", tenant_id="t1", owner_user_id="u3", config_overrides={},
                share_policy=SharePolicy(scope=ShareScope.PUBLIC),
            )

            visible = await repo.list_visible("t1", "u1", "d1")
            assert len(visible) == 2  # own instance + public
            slugs = {i.manifest_slug for i in visible}
            assert slugs == {"a", "c"}

        asyncio.run(run())
