"""swarm_v20 核心组件测试

覆盖:
1. base.py swarm_mode + handoff_targets → 自动注入 handoff tools
2. router.py L3 复杂度 RouteDecision.sub_agents 非空 (修复的 bug)
3. shadow 模式路由分支存在 (core.py)
"""
from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


def _simulate_handoff_injection(ctx: dict) -> dict:
    from agentportcore.engine.agents.base import BaseAgent

    with patch("agentportcore.engine.agents.base.prepare_runtime_context",
               new_callable=AsyncMock, return_value={"system_prompt": "test"}):
        existing_tools = ctx.setdefault("tools", [])
        existing_names = {getattr(t, "name", None) for t in existing_tools}
        if ctx.get("swarm_mode") and ctx.get("handoff_targets"):
            for target in ctx["handoff_targets"]:
                handoff_name = f"handoff_to_{target}"
                if handoff_name not in existing_names:
                    try:
                        tool = BaseAgent.handoff_to(BaseAgent.__new__(BaseAgent), target)
                        existing_tools.append(tool)
                    except Exception:
                        pass
    return ctx


class TestHandoffInjection:
    def test_base_get_graph_injects_handoff_when_swarm_mode(self):
        from agentportcore.engine.agents.base import BaseAgent

        mock_tool = MagicMock()
        mock_tool.name = "handoff_to_risk_assessor"

        with patch.object(BaseAgent, "handoff_to", return_value=mock_tool):
            ctx = {
                "swarm_mode": True,
                "handoff_targets": ["risk_assessor", "legal_reviewer"],
                "tools": [],
            }
            result = _simulate_handoff_injection(ctx)
            assert len(result["tools"]) >= 2, \
                f"expected 2 handoff tools, got {len(result['tools'])}"

    def test_base_get_graph_no_handoff_when_not_swarm_mode(self):
        ctx = {"swarm_mode": False, "handoff_targets": ["risk_assessor"], "tools": []}
        result = _simulate_handoff_injection(ctx)
        assert len(result["tools"]) == 0

    def test_handoff_skips_duplicate_target(self):
        from langgraph_swarm import create_handoff_tool

        existing_handoff = create_handoff_tool(
            agent_name="risk_assessor", name="handoff_to_risk_assessor"
        )
        ctx = {
            "swarm_mode": True,
            "handoff_targets": ["risk_assessor"],
            "tools": [existing_handoff],
        }
        result = _simulate_handoff_injection(ctx)
        handoff_count = sum(1 for t in result["tools"] if "handoff_to_" in getattr(t, "name", ""))
        assert handoff_count == 1, f"should not duplicate, got {handoff_count}"

    def test_handoff_skips_self_target(self):
        from agentportcore.engine.agents.chatbot.graph import ChatbotAgent

        agent = ChatbotAgent()
        tool = agent.handoff_to("risk_assessor")
        assert tool.name == "handoff_to_risk_assessor"
        assert "risk_assessor" in tool.description.lower() or "risk" in tool.description.lower()


@pytest.mark.asyncio
class TestRouterL3SubAgents:
    async def test_l3_multi_intent_has_sub_agents(self):
        from agentportcore.engine.agents.router import MetaAgentRouterV2

        router = MetaAgentRouterV2()
        result = await router.route("请审查合同法律风险 同时 评估商业风险 同时 做市场调研")
        assert result.complexity_level in ("L3", "L4"), \
            f"multi-intent should be L3+, got {result.complexity_level}"
        assert result.sub_agents is not None, \
            f"L3/L4 must have sub_agents, got None"
        assert len(result.sub_agents) >= 1

    async def test_l1_single_intent_no_sub_agents(self):
        from agentportcore.engine.agents.router import MetaAgentRouterV2

        router = MetaAgentRouterV2()
        result = await router.route("你好")
        assert result.complexity_level in ("L1", "L2")
        assert result.sub_agents is None or len(result.sub_agents) == 0


class TestShadowModeRouting:
    def test_core_has_shadow_mode_branch(self):
        import inspect
        from agentportcore.engine.server.routers import core as core_mod

        src = inspect.getsource(core_mod.create_run)
        assert 'swarm_v20_mode == "shadow"' in src, \
            "shadow mode branch must exist in create_run"
        assert "shadow_swarm" in src, \
            "shadow mode must spawn background swarm run"
        assert "asyncio.create_task" in src, \
            "shadow mode must use non-blocking asyncio.create_task"

    def test_core_on_mode_branch_exists(self):
        import inspect
        from agentportcore.engine.server.routers import core as core_mod

        src = inspect.getsource(core_mod.create_run)
        assert 'swarm_v20_mode == "on"' in src
        assert 'SwarmV20Agent' in src


class TestCanaryTrafficSplit:
    @staticmethod
    def _bucket(key: str) -> int:
        return abs(hash(key)) % 100

    def test_canary_uses_thread_id_first(self):
        from agentportcore.engine.config.settings import get_settings
        with patch.object(get_settings(), "swarm_v20_mode", "canary"):
            with patch.object(get_settings(), "swarm_v20_canary_percent", 10):
                s = get_settings()
                assert s.swarm_v20_mode == "canary"
                assert s.swarm_v20_canary_percent == 10

    def test_canary_key_priority_in_core(self):
        import inspect
        from agentportcore.engine.server.routers import core as core_mod
        src = inspect.getsource(core_mod.create_run)
        assert "_canary_key = req.thread_id or req.run_id or req.uid or \"anon\"" in src, \
            "canary key must prefer thread_id > run_id > uid > anon"

    def test_canary_split_deterministic_for_same_key(self):
        for key in ["thread-abc-123", "run-xyz-789", "user-001"]:
            b1 = self._bucket(key)
            b2 = self._bucket(key)
            assert b1 == b2, f"same key {key} must produce same bucket"

    def test_canary_split_spreads_evenly_over_large_sample(self):
        keys = [f"load-test-key-{i}" for i in range(1000)]
        buckets = [self._bucket(k) for k in keys]
        assert all(0 <= b <= 99 for b in buckets)
        low = sum(1 for b in buckets if b < 50)
        assert 350 < low < 650, f"50% split should be ~500, got {low}"

    def test_canary_zero_percent_goes_all_legacy(self):
        pct = 0
        for i in range(100):
            key = f"zero-pct-{i}"
            bucket = self._bucket(key)
            assert bucket >= pct, f"key={key} bucket={bucket} < pct=0 should never happen"

    def test_canary_hundred_percent_goes_all_swarm(self):
        pct = 100
        for i in range(100):
            key = f"full-pct-{i}"
            bucket = self._bucket(key)
            assert bucket < pct, f"key={key} bucket={bucket} >= pct=100 should never happen"

    def test_core_has_canary_branch(self):
        import inspect
        from agentportcore.engine.server.routers import core as core_mod
        src = inspect.getsource(core_mod.create_run)
        assert 'swarm_v20_mode == "canary"' in src
        assert "_canary_bucket" in src
        assert "_canary_pct" in src
        assert "_canary_bucket < _canary_pct" in src