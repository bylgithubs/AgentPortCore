"""DeepAgents + FederationRouter L4 联邦路由集成测试。

覆盖场景:
  1. FederationRouter route_task() 精确 engine_type 匹配
  2. FederationRouter 无匹配时 general 类型兜底
  3. FederationRouter 全部不可用时 fallback_engine 硬编码
  4. FederationRouter 加权最小并发负载均衡
  5. FederationRouter metrics histogram 埋点
  6. DeepAgentsOrchestrator patch fallback (SDK 未安装)
  7. DeepAgentsOrchestrator 真实 SDK ok 路径
  8. FederationRouter + DeepAgents 串联
  9. FederationRouter heartbeat 超时 + 刷新

硬边界: 测试只走 contracts → application → domain
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import pytest
from agentportcore.engine.domain.dynamic.services.deepagents_adapter import (
    DeepAgentsOrchestrator,
    DeepAgentsUnavailableError,
)
from agentportcore.engine.domain.dynamic.services.federation_router import (
    EngineEndpoint,
    FederationRouter,
)


class TestFederationRouterRouting:
    def setup_method(self) -> None:
        self.router = FederationRouter()
        self.router.register(EngineEndpoint("ai_coder", "http://ai-coder:8080", engine_type="code", weight=2.0))
        self.router.register(EngineEndpoint("general_a", "http://gen-a:8080", engine_type="general", weight=1.0))
        self.router.register(EngineEndpoint("general_b", "http://gen-b:8080", engine_type="general", weight=1.0))

    def test_exact_engine_type_match(self) -> None:
        chosen = self.router.route_task(task_desc="重构 auth", agent_type="code")
        assert chosen.engine_id == "ai_coder"
        assert chosen.engine_type == "code"

    def test_general_fallback_when_no_exact_match(self) -> None:
        chosen = self.router.route_task(task_desc="法律审查", agent_type="legal_review")
        assert chosen.engine_type == "general"

    def test_fallback_engine_when_all_unhealthy(self) -> None:
        for ep_id in list(self.router._endpoints.keys()):
            self.router._endpoints[ep_id].healthy = False
        chosen = self.router.route_task(task_desc="refactor", agent_type="code")
        assert chosen.engine_id == FederationRouter.FALLBACK_ENGINE_ID
        assert chosen.base_url == FederationRouter.FALLBACK_ENGINE_URL

    def test_weighted_least_concurrency(self) -> None:
        self.router._endpoints["general_a"].concurrency = 5
        self.router._endpoints["general_b"].concurrency = 1
        chosen = self.router.route_task(task_desc="生成报告", agent_type="report")
        assert chosen.engine_id == "general_b"

    def test_empty_router_uses_fallback(self) -> None:
        router = FederationRouter()
        chosen = router.route_task(task_desc="any", agent_type="any")
        assert chosen.engine_id == FederationRouter.FALLBACK_ENGINE_ID

    def test_metrics_histogram_recorded(self) -> None:
        from agentportcore.engine.infrastructure.observability.metrics import metrics
        from agentportcore.engine.infrastructure.observability.metrics_prometheus import render_all

        metrics._histograms.clear()
        self.router.route_task(task_desc="t1", agent_type="code")
        self.router.route_task(task_desc="t2", agent_type="code")
        output = render_all()
        router_lines = [
            l
            for l in output.splitlines()
            if "agentportcore_federation_router_duration_seconds" in l and not l.startswith("#")
        ]
        assert len(router_lines) >= 2


class TestDeepAgentsFallback:
    def test_fallback_when_sdk_not_installed(self) -> None:
        with patch(
            "agentportcore.engine.domain.dynamic.services.deepagents_adapter._import_deepagents",
            side_effect=DeepAgentsUnavailableError("no deepagents"),
        ):
            da = DeepAgentsOrchestrator(auto_install_fallback=True)
            assert da.is_available is False
            result = asyncio.run(
                da.run_deep_agent_loop(
                    user_input="全栈重构",
                    subtasks=[{"id": "t1", "desc": "重构 auth"}],
                    agents=[],
                )
            )
            assert result["status"] == "fallback"
            assert result.get("deepagents_available") is False

    def test_real_sdk_available_returns_ok_or_fallback(self) -> None:
        da = DeepAgentsOrchestrator(auto_install_fallback=True)
        if not da.is_available:
            pytest.skip("DeepAgents SDK not installed")
        assert da.is_available is True
        result = asyncio.run(
            da.run_deep_agent_loop(
                user_input="测试深度编排",
                subtasks=[{"id": "s1", "desc": "单元测试"}],
                agents=[{"name": "tester", "skills": ["pytest"]}],
            )
        )
        assert result["engine"] in ("deepagents", "langgraph_wave_parallel")
        assert "status" in result
        assert "engine" in result


class TestFederationDeepAgentsIntegration:
    def test_router_then_deepagents_fallback_chain(self) -> None:
        router = FederationRouter()
        router.register(EngineEndpoint("coder_remote", "http://coder-remote:8080", engine_type="code"))
        da = DeepAgentsOrchestrator(auto_install_fallback=True)

        chosen = router.route_task(task_desc="重构 auth", agent_type="code")
        assert chosen.engine_id == "coder_remote"

        deep_result = asyncio.run(
            da.run_deep_agent_loop(
                user_input="重构 auth 模块",
                subtasks=[{"id": "s1", "desc": "抽取 AuthPort interface"}],
                agents=[],
            )
        )
        assert deep_result["engine"] in ("deepagents", "langgraph_wave_parallel")


class TestFederationHeartbeat:
    def setup_method(self) -> None:
        self.router = FederationRouter()
        self.router.register(EngineEndpoint("e1", "http://e1:8080", engine_type="general"))

    def test_stale_endpoint_marked_unhealthy(self) -> None:
        ep = self.router._endpoints["e1"]
        ep.last_heartbeat = time.time() - self.router.HEARTBEAT_TIMEOUT_S - 10
        chosen = self.router.route_task(task_desc="any", agent_type="any")
        assert chosen.engine_id == FederationRouter.FALLBACK_ENGINE_ID

    def test_refresh_heartbeat_keeps_healthy(self) -> None:
        ep = self.router._endpoints["e1"]
        ep.last_heartbeat = time.time() - self.router.HEARTBEAT_TIMEOUT_S + 10
        chosen = self.router.route_task(task_desc="any", agent_type="any")
        assert chosen.engine_id == "e1"