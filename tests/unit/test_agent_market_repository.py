from __future__ import annotations

from agentportcore.engine.infrastructure.postgres.agent_market_repository import (
    AgentMarketRepository,
    AgentRecord,
)


class TestAgentMarketRepository:
    def test_register_and_get(self):
        repo = AgentMarketRepository()
        record = AgentRecord(agent_id="a1", slug="chatbot", capabilities=["chat"])
        repo.register(record)
        assert repo.get("a1") is record

    def test_unregister(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="a1"))
        assert repo.unregister("a1") is True
        assert repo.get("a1") is None
        assert repo.unregister("a1") is False

    def test_list_all(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="b", slug="b"))
        repo.register(AgentRecord(agent_id="a", slug="a"))
        all_agents = repo.list_all()
        assert len(all_agents) == 2
        assert all_agents[0].slug == "a"

    def test_update_stats(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="a1", success_rate=1.0, avg_latency_ms=0.0))
        repo.update_stats("a1", success=True, latency_ms=100.0)
        repo.update_stats("a1", success=False, latency_ms=200.0)
        agent = repo.get("a1")
        assert agent.total_calls == 2
        assert 0.4 < agent.success_rate < 0.6  # 1/2 = 0.5
        assert 149 < agent.avg_latency_ms < 151  # 300/2 = 150

    def test_update_stats_unknown_agent_no_error(self):
        repo = AgentMarketRepository()
        repo.update_stats("nope", success=True, latency_ms=50.0)

    def test_find_by_capabilities_exact(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="a1", capabilities=["web_search", "code_exec"]))
        repo.register(AgentRecord(agent_id="a2", capabilities=["chat"]))
        repo.register(AgentRecord(agent_id="a3", capabilities=["web_search"]))
        results = repo.find_by_capabilities(["web_search"], top_k=5)
        ids = [a.agent_id for a in results]
        assert "a1" in ids  # 完全匹配
        assert "a3" in ids  # 部分匹配
        assert "a2" not in ids  # 不相关

    def test_find_by_capabilities_empty(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="a1", capabilities=["chat"]))
        results = repo.find_by_capabilities([])
        assert len(results) == 1

    def test_find_by_capabilities_top_k(self):
        repo = AgentMarketRepository()
        for i in range(10):
            repo.register(AgentRecord(agent_id=f"a{i}", capabilities=["chat"]))
        results = repo.find_by_capabilities(["chat"], top_k=3)
        assert len(results) == 3

    def test_stats_summary(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="a1", is_remote=False))
        repo.register(AgentRecord(agent_id="a2", is_remote=True))
        s = repo.stats_summary()
        assert s == {"total_agents": 2, "remote_agents": 1, "local_agents": 1}

    def test_same_id_overwrite(self):
        repo = AgentMarketRepository()
        repo.register(AgentRecord(agent_id="a1", slug="old"))
        repo.register(AgentRecord(agent_id="a1", slug="new"))
        assert repo.get("a1").slug == "new"
