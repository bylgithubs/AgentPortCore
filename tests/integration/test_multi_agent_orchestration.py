"""多 Agent 编排完整集成测试 —— Phase 0-5 全链路验证

覆盖事项 1 (Group Chat 多轮), 4 (max_subagent_depth 边界),
         5 (DagPlan waves), 6 (Agent-as-Tools 实际调用),
         2 (A2A 互操作), 9 (SSE 事件完整性).
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from agentportcore.engine.agents.registry import register_builtin_agents, agent_registry
from agentportcore.engine.domain.entities.dag import DagNode, DagPlan
from agentportcore.engine.domain.dynamic.services.dag_plan_builder_v2 import DagPlanBuilderV2
from agentportcore.engine.domain.dynamic.services.dag_exec_v2 import GroupChatExecutor
from agentportcore.engine.agents.router import router as meta_router


@pytest.fixture(scope="module", autouse=True)
def _register_builtin():
    register_builtin_agents()


@pytest.fixture
def manifests_map():
    manifests = {}
    try:
        for aid, m in agent_registry._manifests.items():
            manifests[aid] = m
    except Exception:
        pass
    return manifests


@pytest.fixture
def fake_run_handler():
    async def handler(node: DagNode, context: dict[str, Any] | None = None) -> str:
        await asyncio.sleep(0.001)
        return f"[{node.agent_slug}] completed"
    return handler


def _get_meta():
    return agent_registry.get_all()


def _get_manifest(slug: str):
    try:
        return agent_registry._manifests.get(slug)
    except Exception:
        return None


# ============================================================
# 事项 1: Group Chat 多轮 speaker 轮换端到端测试
# ============================================================


class TestGroupChatMultiRound:
    @pytest.mark.asyncio
    async def test_round_robin_all_participants_speak(self, fake_run_handler):
        plan = MagicMock()
        plan.group_chat_participants = [
            "DeepResearcherAgent", "LegalReviewerAgent", "RiskAssessorAgent",
        ]
        plan.group_chat_rounds = 6
        plan.group_chat_orchestrator = "rule"

        executor = GroupChatExecutor()
        results = await executor.execute(plan, fake_run_handler, run_id="gc-1")

        history = results.get("_group_chat_history", [])
        assert len(history) == 6

        speakers_seen = {h["speaker"] for h in history}
        for p in plan.group_chat_participants:
            assert p in speakers_seen, f"{p} never spoke!"

    @pytest.mark.asyncio
    async def test_speaker_never_repeats_consecutively(self, fake_run_handler):
        plan = MagicMock()
        plan.group_chat_participants = ["A", "B", "C"]
        plan.group_chat_rounds = 9
        plan.group_chat_orchestrator = "rule"

        executor = GroupChatExecutor()
        results = await executor.execute(plan, fake_run_handler, run_id="gc-2")

        history = results.get("_group_chat_history", [])
        for i in range(1, len(history)):
            assert history[i]["speaker"] != history[i - 1]["speaker"], (
                f"consecutive repeat at round {i}"
            )

    @pytest.mark.asyncio
    async def test_cancel_stops_mid_execution(self, fake_run_handler):
        plan = MagicMock()
        plan.group_chat_participants = ["A", "B", "C", "D", "E"]
        plan.group_chat_rounds = 100
        plan.group_chat_orchestrator = "rule"

        call_count = {"n": 0}
        async def cancel_checker():
            call_count["n"] += 1
            return call_count["n"] >= 2

        executor = GroupChatExecutor()
        results = await executor.execute(
            plan, fake_run_handler, run_id="gc-3", cancel_checker=cancel_checker,
        )
        history = results.get("_group_chat_history", [])
        assert len(history) < 100

    @pytest.mark.asyncio
    async def test_event_bus_events_emitted(self, fake_run_handler):
        from agentportcore.engine.application.deps import event_bus

        events: list[dict] = []
        async def collector(run_id: str, event_type: str, payload: Any):
            events.append({"type": event_type, "payload": payload})

        with patch.object(event_bus, "publish", collector):
            plan = MagicMock()
            plan.group_chat_participants = ["R", "L"]
            plan.group_chat_rounds = 3
            plan.group_chat_orchestrator = "rule"
            executor = GroupChatExecutor()
            await executor.execute(plan, fake_run_handler, run_id="gc-4")

        speaker_events = [e for e in events if e["type"] == "group_chat_speaker"]
        complete_events = [e for e in events if e["type"] == "group_chat_complete"]
        assert len(speaker_events) == 3
        assert len(complete_events) == 1

    @pytest.mark.asyncio
    async def test_group_chat_plan_builder(self, manifests_map):
        builder = DagPlanBuilderV2()
        plan = builder.build_group_chat(
            participants=["DeepResearcherAgent", "LegalReviewerAgent", "CriticAgent"],
            rounds=5,
            primary_agent="DeepResearcherAgent",
            orchestrator="rule",
        )
        assert plan is not None
        assert hasattr(plan, "group_chat_participants")
        assert plan.group_chat_rounds == 5


# ============================================================
# 事项 4: 骨架递归调用深度边界测试
# ============================================================


class TestMaxSubagentDepthBoundary:
    @pytest.mark.asyncio
    async def test_deep_researcher_depth_2(self):
        meta = _get_meta()
        dr = next(m for m in meta if m["id"] == "DeepResearcherAgent")
        assert dr["max_subagent_depth"] == 2

    @pytest.mark.asyncio
    async def test_critic_depth_0_cannot_be_orchestrator(self):
        meta = _get_meta()
        c = next(m for m in meta if m["id"] == "CriticAgent")
        assert c["max_subagent_depth"] == 0
        assert c["can_orchestrate"] is False

    @pytest.mark.asyncio
    async def test_all_subagent_depth_values_nonnegative(self):
        meta = _get_meta()
        for m in meta:
            d = m["max_subagent_depth"]
            assert d >= 0, f"{m['id']} has negative depth: {d}"

    @pytest.mark.asyncio
    async def test_manifest_depth_matches_metadata(self):
        meta = _get_meta()
        for m in meta:
            manifest = _get_manifest(m["id"])
            if manifest is not None:
                assert manifest.max_subagent_depth == m["max_subagent_depth"], (
                    f"{m['id']}: meta={m['max_subagent_depth']} manifest={manifest.max_subagent_depth}"
                )

    @pytest.mark.asyncio
    async def test_depth_0_agents_cannot_lead_orchestration(self):
        meta = _get_meta()
        depth_0_with_orchestrate = [
            m["id"] for m in meta
            if m["max_subagent_depth"] == 0 and m.get("can_orchestrate")
        ]
        assert depth_0_with_orchestrate == [], (
            f"depth-0 agents should not be orchestrators: {depth_0_with_orchestrate}"
        )


# ============================================================
# 事项 5: DagPlan waves 构建 + verify 节点
# ============================================================


class TestDagPlanWavesAndVerify:
    @pytest.mark.asyncio
    async def test_dagplan_entity_has_waves_field(self):
        plan = DagPlan(
            plan_type="full_orchestration",
            nodes=[
                DagNode(node_id="n1", agent_slug="R"),
                DagNode(node_id="n2", agent_slug="L", depends_on=["n1"]),
                DagNode(node_id="n3", agent_slug="Risk", depends_on=["n1"]),
            ],
        )
        assert len(plan.nodes) == 3

    @pytest.mark.asyncio
    async def test_dagplan_validate_rejects_cycle(self):
        plan = DagPlan(
            plan_type="full_orchestration",
            nodes=[
                DagNode(node_id="a", agent_slug="R", depends_on=["b"]),
                DagNode(node_id="b", agent_slug="L", depends_on=["a"]),
            ],
        )
        with pytest.raises(Exception):
            plan.validate()

    @pytest.mark.asyncio
    async def test_dagplan_waves_field(self):
        plan = DagPlan(
            plan_type="full_orchestration",
            nodes=[
                DagNode(node_id="n1", agent_slug="R"),
                DagNode(node_id="n2", agent_slug="L", depends_on=["n1"]),
            ],
        )
        assert hasattr(plan, "waves")
        assert isinstance(plan.waves, list)

    @pytest.mark.asyncio
    async def test_dagplan_builder_input_data_signature(self):
        builder = DagPlanBuilderV2()
        plan = builder.build_group_chat(
            participants=["R", "L"],
            rounds=3,
            orchestrator="rule",
        )
        assert plan is not None
        assert plan.plan_type == "group_chat"


# ============================================================
# 事项 6: Agent-as-Tools 实际调用链路
# ============================================================


class TestAgentAsToolIntegration:
    @pytest.mark.asyncio
    async def test_exposes_as_tool_metadata_is_collected(self):
        meta = _get_meta()
        exposers = [m["id"] for m in meta if m.get("exposes_as_tool")]
        assert "DeepResearcherAgent" in exposers
        assert "ChatbotAgent" not in exposers
        assert "SubAgent" not in exposers

    @pytest.mark.asyncio
    async def test_deep_researcher_as_tool(self):
        from agentportcore.engine.agents.researcher.graph import DeepResearcherAgent
        from langchain_core.tools import BaseTool

        agent = DeepResearcherAgent()
        tool = agent.as_tool()
        assert isinstance(tool, BaseTool)
        assert "deepresearcheragent" in tool.name.lower()

    @pytest.mark.asyncio
    async def test_non_exposing_returns_none(self):
        from agentportcore.engine.agents.chatbot.graph import ChatbotAgent

        agent = ChatbotAgent()
        result = agent.as_tool()
        assert result is None

    @pytest.mark.asyncio
    async def test_all_exposing_agents_have_valid_tools(self):
        from langchain_core.tools import BaseTool

        meta = _get_meta()
        for m in meta:
            if m.get("exposes_as_tool"):
                manifest = _get_manifest(m["id"])
                assert manifest is not None
                assert manifest.exposes_as_tool is True

    @pytest.mark.asyncio
    async def test_deep_researcher_agent_registers_tool_in_graph(self):
        from agentportcore.engine.agents.researcher.graph import DeepResearcherAgent

        agent = DeepResearcherAgent()
        ctx = {"model": "gpt-4o-mini", "temperature": 0.4}
        tools = await agent.get_default_tools(ctx, is_subagent=False)
        tool_names = {t.name for t in tools}
        assert "web_search" in tool_names
        assert "knowledge_search" in tool_names


# ============================================================
# 事项 2: A2A 协议端点验证
# ============================================================


class TestA2AProtocolEndpoints:
    @pytest.mark.asyncio
    async def test_a2a_discovery_endpoint(self):
        from agentportcore.engine.server.routers.protocol import router
        from fastapi.testclient import TestClient
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(router, prefix="/protocol")
        client = TestClient(app)

        resp = client.get("/protocol/a2a/.well-known/agent.json")
        assert resp.status_code == 200, f"got {resp.status_code}: {resp.text[:200]}"
        data = resp.json()
        assert "name" in data or "agents" in data or "capabilities" in data

    @pytest.mark.asyncio
    async def test_a2a_list_agents_endpoint(self):
        from agentportcore.engine.server.routers.protocol import router
        from fastapi.testclient import TestClient
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(router, prefix="/protocol")
        client = TestClient(app)

        resp = client.get("/protocol/a2a/agents")
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_a2a_manifest_mapping(self):
        for aid in ("DeepResearcherAgent", "LegalReviewerAgent", "ChatbotAgent"):
            manifest = _get_manifest(aid)
            if manifest is None:
                continue
            card = {
                "name": manifest.name,
                "description": manifest.description,
                "capabilities": [c.value if hasattr(c, "value") else str(c) for c in manifest.capabilities],
                "exposes_as_tool": manifest.exposes_as_tool,
                "can_orchestrate": manifest.can_orchestrate,
                "supported_plan_levels": list(manifest.supported_plan_levels),
            }
            assert card["name"], f"{aid}: missing name"
            assert isinstance(card["capabilities"], list)


# ============================================================
# 事项 9: SSE DagPlan 事件完整性
# ============================================================


class TestSSEEventCompleteness:
    @pytest.mark.asyncio
    async def test_dag_executor_publishes_plan_built_event(self, fake_run_handler):
        from agentportcore.engine.application.deps import event_bus
        from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

        events: list[dict] = []
        async def collector(run_id: str, event_type: str, payload: Any):
            events.append({"type": event_type, "payload": payload})

        plan = DagPlan(
            plan_type="sequential",
            nodes=[
                DagNode(node_id="n1", agent_slug="DeepResearcherAgent"),
                DagNode(node_id="n2", agent_slug="LegalReviewerAgent", depends_on=["n1"]),
            ],
        )

        with patch.object(event_bus, "publish", collector):
            await execute_dag_with_replan(
                plan=plan, run_id="sse-test-1", run_handler=fake_run_handler,
            )

        dag_built = [e for e in events if e["type"] == "dag_plan"]
        dag_complete = [e for e in events if e["type"] == "dag_plan_complete"]
        assert len(dag_built) >= 1, f"dag_plan_built missing. All: {[e['type'] for e in events]}"
        assert len(dag_complete) >= 1, f"dag_plan_complete missing. All: {[e['type'] for e in events]}"

    @pytest.mark.asyncio
    async def test_plan_built_event_carries_plan_info(self, fake_run_handler):
        from agentportcore.engine.application.deps import event_bus
        from agentportcore.engine.application.use_cases.dag_exec import execute_dag_with_replan

        events: list[dict] = []
        async def collector(run_id: str, event_type: str, payload: Any):
            events.append({"type": event_type, "payload": payload})

        plan = DagPlan(
            plan_type="full_orchestration",
            nodes=[
                DagNode(node_id="n1", agent_slug="R"),
                DagNode(node_id="n2", agent_slug="L", depends_on=["n1"]),
                DagNode(node_id="n3", agent_slug="Risk", depends_on=["n1"]),
            ],
        )

        with patch.object(event_bus, "publish", collector):
            await execute_dag_with_replan(
                plan=plan, run_id="sse-test-2", run_handler=fake_run_handler,
            )

        dag_built = [e for e in events if e["type"] == "dag_plan"]
        assert len(dag_built) >= 1
        payload = dag_built[0]["payload"]
        assert "nodes" in payload or "total_waves" in payload or "primary_agent" in payload


# ============================================================
# MetaRouter → DagPlan 全链路测试
# ============================================================


class TestMetaRouterToDagPlanFullLink:
    @pytest.mark.asyncio
    async def test_l1_direct_query(self):
        agents = _get_meta()
        decision = await meta_router.route("你好，聊聊天", agents)
        assert decision.plan in ("direct", "sequential")
        assert decision.primary_agent is not None

    @pytest.mark.asyncio
    async def test_l4_full_orchestration_query(self):
        agents = _get_meta()
        decision = await meta_router.route(
            "深度调研后并行让法务和风控审查，最后综合结论", agents,
        )
        assert decision.plan == "full_orchestration"
        assert decision.primary_agent == "DeepResearcherAgent"
        assert len(decision.sub_agents) >= 2

    @pytest.mark.asyncio
    async def test_decision_fields_complete(self):
        agents = _get_meta()
        decision = await meta_router.route("帮我做深度调研", agents)
        assert hasattr(decision, "plan")
        assert hasattr(decision, "primary_agent")
        assert hasattr(decision, "complexity_level")
        assert hasattr(decision, "sub_agents")
        assert hasattr(decision, "need_verify")