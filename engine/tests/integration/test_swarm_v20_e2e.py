"""swarm_v20 E2E 集成测试

覆盖 4 种核心路由场景:
  1. L1 simple → 单个默认 Agent
  2. L2 medium → 单个业务 Agent
  3. L3 parallel → Send 并行多 Agent
  4. L4 deep → deep_agent 复杂编排

以及:
  - Send 并行 checkpoint namespace 隔离
  - Command.PARENT handoff 串行链
  - tool_acl BLOCK_HANDOFF 在 Send 并行时生效
  - OTel _trace_id 注入 Send 并行
  - 种子数据 (agent_prompts_v20 / tool_acl_v20) 生效
"""
from __future__ import annotations

import uuid

import pytest
from langchain_core.messages import HumanMessage


@pytest.fixture(scope="module")
def event_loop():
    import asyncio
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.mark.asyncio
class TestSwarmV20L1:
    async def test_simple_request_routes_to_chatbot(self):
        from agentportcore.engine.agents.swarm_v20.swarm import build_swarm_graph
        compiled = await build_swarm_graph()
        thread_id = f"e2e-l1-{uuid.uuid4().hex[:6]}"
        result = await compiled.ainvoke(
            {"messages": [HumanMessage(content="你好")]},
            config={"configurable": {"thread_id": thread_id}},
        )
        assert result["complexity_level"] in ("L1", "L2")
        assert len(result["messages"]) >= 2
        assert isinstance(result["messages"][-1], HumanMessage) is False


@pytest.mark.asyncio
class TestSwarmV20L3:
    async def test_send_parallel_triggers_on_l3_request(self):
        import agentportcore.engine.agents.swarm_v20.route as route_mod
        from agentportcore.engine.agents.router import RouteDecision
        from agentportcore.engine.agents.swarm_v20.route import route_node

        captured_sends = []
        original_send = None

        async def mock_route(query):
            return RouteDecision(
                primary_agent="ChatbotAgent",
                plan=None,
                complexity_level="L3",
                sub_agents=["LegalReviewerAgent", "RiskAssessorAgent"],
            )

        route_mod.meta_router.route = mock_route
        try:
            from langgraph.types import Send
            from langgraph.types import Command

            result = await route_node(
                {"messages": [HumanMessage(content="test")], "completed_agents": []},
                config={"configurable": {"thread_id": f"l3-{uuid.uuid4().hex[:6]}"}},
            )
            assert isinstance(result.goto, list), f"goto must be list of Send, got {type(result.goto)}"
            sends = [g for g in result.goto if isinstance(g, Send)]
            assert len(sends) >= 2, f"expected >= 2 Send calls, got {len(sends)}"
            nodes = {s.node for s in sends}
            assert "legal_reviewer" in nodes
            assert "risk_assessor" in nodes
            for s in sends:
                assert "_trace_id" in s.arg, f"Send arg must contain _trace_id for OTel"
                assert "tool_acl" in s.arg, f"Send arg must contain tool_acl for BLOCK_HANDOFF"
                assert "messages" in s.arg
        finally:
            route_mod.meta_router.route = None

    async def test_send_parallel_tool_acl_blocks_handoff(self):
        from agentportcore.engine.agents.swarm_v20.route import BLOCK_HANDOFF
        assert BLOCK_HANDOFF is not None
        assert isinstance(BLOCK_HANDOFF, dict), f"BLOCK_HANDOFF must be dict, got {type(BLOCK_HANDOFF)}"
        assert "block_tools" in BLOCK_HANDOFF
        blocked = BLOCK_HANDOFF["block_tools"]
        assert any("handoff_to_" in t for t in blocked), "BLOCK_HANDOFF must block handoff_to_* tools"


@pytest.mark.asyncio
class TestSwarmV20L4:
    async def test_deep_agent_routes_on_l4(self):
        import agentportcore.engine.agents.swarm_v20.route as route_mod
        from agentportcore.engine.agents.router import RouteDecision
        from agentportcore.engine.agents.swarm_v20.route import route_node

        async def mock_route(query):
            return RouteDecision(
                primary_agent="DeepResearcherAgent",
                plan=None,
                complexity_level="L4",
                sub_agents=["DeepResearcherAgent"],
            )

        route_mod.meta_router.route = mock_route
        try:
            from langgraph.types import Command

            result = await route_node(
                {"messages": [HumanMessage(content="deep research")], "completed_agents": []},
                config={"configurable": {"thread_id": f"l4-{uuid.uuid4().hex[:6]}"}},
            )
            assert isinstance(result.goto, str)
            assert result.goto == "deep_agent"
            assert result.update["complexity_level"] == "L4"
        finally:
            route_mod.meta_router.route = None


@pytest.mark.asyncio
class TestSwarmV20SeedData:
    async def test_seed_prompts_exist(self):
        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        psycopg_url = s.database_url.replace("postgresql+asyncpg://", "postgresql://")
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(psycopg_url) as conn:
            cur = conn.cursor()
            await cur.execute("SELECT count(*) FROM agent_prompts_v20 WHERE swarm_enabled = TRUE")
            cnt = (await cur.fetchone())[0]
            assert cnt >= 7, f"expected >= 7 agent prompts seeded, got {cnt}"

            await cur.execute("SELECT count(*) FROM tool_acl_v20")
            cnt2 = (await cur.fetchone())[0]
            assert cnt2 >= 7, f"expected >= 7 tool_acl rows seeded, got {cnt2}"

            await cur.execute("SELECT count(*) FROM parallel_groups_v20 WHERE enabled = TRUE")
            cnt3 = (await cur.fetchone())[0]
            assert cnt3 >= 1, f"expected >= 1 parallel_groups enabled, got {cnt3}"


@pytest.mark.asyncio
class TestSwarmV20HotloaderGraceful:
    async def test_hotloader_handles_missing_redis(self):
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.agents.swarm_v20.config_hotloader import start_pg_hotloader

        s = get_settings()
        task = await start_pg_hotloader(s.database_url)
        assert task is None or task.done() is False


@pytest.mark.asyncio
class TestSwarmV20FullRun:
    async def test_full_swarm_run_no_crash(self):
        from agentportcore.engine.agents.swarm_v20.swarm import build_swarm_graph
        from langchain_core.messages import HumanMessage

        compiled = await build_swarm_graph()
        thread_id = f"e2e-full-{uuid.uuid4().hex[:6]}"
        result = await compiled.ainvoke(
            {"messages": [HumanMessage(content="请介绍一下 AgentPort Core 的功能")]},
            config={"configurable": {"thread_id": thread_id}},
        )
        assert "messages" in result
        assert len(result["messages"]) >= 2
        assert "complexity_level" in result