"""摘要树节点接入主推理上下文的验证 (激活 build_session_context 读链路).

覆盖:
- WorkingMemoryAssembler 把 summary_nodes 纳入组装, 优先级位于 recent_message 之后、recalled_fragment 之前
- 超 token 预算时 summary_node 被裁剪 (保高优先级)
- build_session_context: 有 query 走向量召回, 无 query 返回全量节点, top_k=0 关闭向量召回
- orchestrator.build_context 端到端: summary_nodes 进入 merged_context
"""
from __future__ import annotations

import pytest

from agentportcore.engine.agents.memory import orchestrator as orch_mod
from agentportcore.engine.agents.memory.retrieval import HybridRetriever
from agentportcore.engine.agents.memory.session_memory import SessionMemoryService
from agentportcore.engine.agents.memory.working_memory import WorkingMemoryAssembler


@pytest.mark.asyncio
async def test_assembler_includes_summary_nodes_and_priority_order():
    assembler = WorkingMemoryAssembler(token_budget=4000)
    wm = await assembler.assemble(
        current_query="部署服务",
        session_summary="根摘要",
        recent_messages=[{"role": "user", "content": "帮我部署"}],
        summary_nodes=[
            {"id": "n1", "summary": "讨论过部署流程", "level": 1, "score": 0.9},
            {"id": "n2", "summary": "配置项 X 曾缺失", "level": 0},
        ],
    )
    assert "讨论过部署流程" in wm.merged_context
    assert "配置项 X 曾缺失" in wm.merged_context
    recent_idx = wm.merged_context.find("[user]")
    node_idx = wm.merged_context.find("[会话摘要节点]")
    assert 0 <= recent_idx < node_idx


@pytest.mark.asyncio
async def test_summary_nodes_trimmed_when_over_budget():
    assembler = WorkingMemoryAssembler(token_budget=20)
    wm = await assembler.assemble(
        current_query="q",
        recent_messages=[{"role": "user", "content": "hi"}],
        summary_nodes=[{"summary": "x" * 400}],
    )
    assert "[user]" in wm.merged_context
    assert "[会话摘要节点]" not in wm.merged_context


@pytest.mark.asyncio
async def test_build_session_context_with_query_uses_vector_search(monkeypatch):
    svc = SessionMemoryService()
    calls: dict = {}

    async def fake_summary(tid):
        calls["summary"] = tid
        return "root"

    async def fake_recent(tid, limit=20):
        calls["recent"] = (tid, limit)
        return [{"role": "user", "content": "a"}]

    async def fake_nodes(tid):
        calls["nodes_full"] = tid
        return [{"summary": "full-node"}]

    async def fake_vector(tid, query, top_k):
        calls["vector"] = (tid, query, top_k)
        return [{"summary": "relevant-node", "score": 0.8}]

    monkeypatch.setattr(svc, "get_session_summary", fake_summary)
    monkeypatch.setattr(svc, "get_recent_messages", fake_recent)
    monkeypatch.setattr(svc, "get_summary_nodes", fake_nodes)
    monkeypatch.setattr(svc, "_vector_search_nodes", fake_vector)

    from agentportcore.engine.config.settings import get_settings

    monkeypatch.setattr(get_settings(), "memory_session_vector_top_k", 5)

    result = await svc.build_session_context("t1", query="部署")
    assert calls.get("vector") == ("t1", "部署", 5)
    assert "nodes_full" not in calls
    assert result["summary"] == "root"
    assert result["summary_nodes"] == [{"summary": "relevant-node", "score": 0.8}]


@pytest.mark.asyncio
async def test_build_session_context_without_query_returns_full_nodes(monkeypatch):
    svc = SessionMemoryService()
    calls: dict = {}

    async def fake_summary(tid):
        return "root"

    async def fake_recent(tid, limit=20):
        return []

    async def fake_nodes(tid):
        calls["nodes_full"] = tid
        return [{"summary": "full-1"}, {"summary": "full-2"}]

    async def fake_vector(tid, query, top_k):
        calls["vector"] = True
        return []

    monkeypatch.setattr(svc, "get_session_summary", fake_summary)
    monkeypatch.setattr(svc, "get_recent_messages", fake_recent)
    monkeypatch.setattr(svc, "get_summary_nodes", fake_nodes)
    monkeypatch.setattr(svc, "_vector_search_nodes", fake_vector)

    from agentportcore.engine.config.settings import get_settings

    monkeypatch.setattr(get_settings(), "memory_session_vector_top_k", 5)

    result = await svc.build_session_context("t1")
    assert "vector" not in calls
    assert calls.get("nodes_full") == "t1"
    assert [n["summary"] for n in result["summary_nodes"]] == ["full-1", "full-2"]


@pytest.mark.asyncio
async def test_build_session_context_top_k_zero_disables_vector(monkeypatch):
    svc = SessionMemoryService()
    calls: dict = {}

    async def fake_summary(tid):
        return "root"

    async def fake_recent(tid, limit=20):
        return []

    async def fake_nodes(tid):
        calls["nodes_full"] = True
        return [{"summary": "full"}]

    async def fake_vector(tid, query, top_k):
        calls["vector"] = True
        return []

    monkeypatch.setattr(svc, "get_session_summary", fake_summary)
    monkeypatch.setattr(svc, "get_recent_messages", fake_recent)
    monkeypatch.setattr(svc, "get_summary_nodes", fake_nodes)
    monkeypatch.setattr(svc, "_vector_search_nodes", fake_vector)

    from agentportcore.engine.config.settings import get_settings

    monkeypatch.setattr(get_settings(), "memory_session_vector_top_k", 0)

    await svc.build_session_context("t1", query="部署")
    assert "vector" not in calls
    assert calls.get("nodes_full") is True


@pytest.mark.asyncio
async def test_build_session_context_vector_empty_falls_back_to_full(monkeypatch):
    svc = SessionMemoryService()
    calls: dict = {}

    async def fake_summary(tid):
        return "root"

    async def fake_recent(tid, limit=20):
        return []

    async def fake_nodes(tid):
        calls["nodes_full"] = True
        return [{"summary": "fallback-node"}]

    async def fake_vector(tid, query, top_k):
        calls["vector"] = True
        return []

    monkeypatch.setattr(svc, "get_session_summary", fake_summary)
    monkeypatch.setattr(svc, "get_recent_messages", fake_recent)
    monkeypatch.setattr(svc, "get_summary_nodes", fake_nodes)
    monkeypatch.setattr(svc, "_vector_search_nodes", fake_vector)

    from agentportcore.engine.config.settings import get_settings

    monkeypatch.setattr(get_settings(), "memory_session_vector_top_k", 5)

    result = await svc.build_session_context("t1", query="部署")
    assert calls.get("vector") is True
    assert calls.get("nodes_full") is True
    assert [n["summary"] for n in result["summary_nodes"]] == ["fallback-node"]


@pytest.mark.asyncio
async def test_build_context_wires_summary_nodes_into_context(monkeypatch):
    async def fake_retrieve(self, query, memory_types=None, top_k=5):
        return []

    async def fake_build(self, tid, *, recent_limit=None, query=None):
        return {
            "conversation_thread_id": tid,
            "summary": "root summary",
            "recent_messages": [{"role": "user", "content": "hi"}],
            "summary_nodes": [
                {"id": "n1", "summary": "部署相关历史", "level": 1, "score": 0.7}
            ],
        }

    monkeypatch.setattr(HybridRetriever, "retrieve", fake_retrieve)
    monkeypatch.setattr(SessionMemoryService, "build_session_context", fake_build)

    wm = await orch_mod.cognitive_orchestrator.build_context(
        agent_slug="default",
        current_query="部署服务",
        conversation_thread_id="t1",
    )
    assert wm.summary_nodes
    assert "部署相关历史" in wm.merged_context
    assert "[会话摘要节点]" in wm.merged_context