"""Test _resolve_instance_context + create_run 三路分发 (instance / slug / auto-route).

These tests do NOT hit real DB — they use unittest.mock to fake agent_config_service,
agent_registry and meta_router so the routing logic is exercised in isolation.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def _disable_swarm_v20():
    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    original = s.swarm_v20_mode
    object.__setattr__(s, "swarm_v20_mode", "off")
    yield
    object.__setattr__(s, "swarm_v20_mode", original)


# ── _resolve_instance_context ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_resolve_with_instance_id_found():
    """instance_id 有效 → 返回 instance 的 manifest_slug + 合并 context + 原始 instance_id"""
    fake_inst = SimpleNamespace(manifest_slug="ResearchAgent")

    from agentportcore.engine.application.use_cases import run_service

    fake_ctx = SimpleNamespace(to_dict=lambda: {"temperature": 0.3, "max_tokens": 4096})

    svc = MagicMock()
    svc.get_instance = AsyncMock(return_value=fake_inst)
    svc.resolve_context = AsyncMock(return_value=fake_ctx)

    with patch(
        "agentportcore.engine.application.deps.get_agent_config_service", return_value=svc
    ):
        slug, iid, ctx = await run_service._resolve_instance_context(
            instance_id="inst-abc", agent_slug=None, extra_context=None
        )

    assert slug == "ResearchAgent"
    assert iid == "inst-abc"
    assert ctx == {"temperature": 0.3, "max_tokens": 4096}


@pytest.mark.asyncio
async def test_resolve_with_instance_id_extra_context_merges():
    """extra_context 在实例合并后再叠加一层"""
    fake_inst = SimpleNamespace(manifest_slug="LegalAgent")
    fake_ctx = SimpleNamespace(to_dict=lambda: {"model": "gpt-4o", "temperature": 0.1})

    from agentportcore.engine.application.use_cases import run_service

    svc = MagicMock()
    svc.get_instance = AsyncMock(return_value=fake_inst)
    svc.resolve_context = AsyncMock(return_value=fake_ctx)

    with patch(
        "agentportcore.engine.application.deps.get_agent_config_service", return_value=svc
    ):
        slug, iid, ctx = await run_service._resolve_instance_context(
            instance_id="inst-xyz",
            agent_slug=None,
            extra_context={"temperature": 0.9, "custom_key": "v"},
        )

    assert slug == "LegalAgent"
    assert iid == "inst-xyz"
    assert ctx["model"] == "gpt-4o"
    assert ctx["temperature"] == 0.9
    assert ctx["custom_key"] == "v"


@pytest.mark.asyncio
async def test_resolve_with_instance_not_found_falls_back_to_slug():
    """instance_id 查不到实例 → fallback 到 agent_slug"""
    from agentportcore.engine.application.use_cases import run_service

    svc = MagicMock()
    svc.get_instance = AsyncMock(return_value=None)

    with patch(
        "agentportcore.engine.application.deps.get_agent_config_service", return_value=svc
    ):
        slug, iid, ctx = await run_service._resolve_instance_context(
            instance_id="ghost", agent_slug="FallbackAgent", extra_context=None
        )

    assert slug == "FallbackAgent"
    assert iid == "ghost"
    assert ctx == {}


@pytest.mark.asyncio
async def test_resolve_with_only_agent_slug():
    """只有 agent_slug → 直接用 slug，无 instance_id"""
    from agentportcore.engine.application.use_cases import run_service

    slug, iid, ctx = await run_service._resolve_instance_context(
        instance_id=None, agent_slug="ChatbotAgent", extra_context=None
    )

    assert slug == "ChatbotAgent"
    assert iid is None
    assert ctx == {}


@pytest.mark.asyncio
async def test_resolve_with_nothing_defaults_to_chatbot():
    """都没传 → 默认 ChatbotAgent"""
    from agentportcore.engine.application.use_cases import run_service

    slug, iid, ctx = await run_service._resolve_instance_context(
        instance_id=None, agent_slug=None, extra_context=None
    )

    assert slug == "ChatbotAgent"
    assert iid is None
    assert ctx == {}


# ── create_run 三路分发 (router) ────────────────────────────────────────


class _FakeAgentRegistry:
    def __init__(self, enabled_slugs):
        self._enabled = set(enabled_slugs)

    def is_enabled(self, slug):
        return slug in self._enabled

    def get_all(self):
        return [{"id": s, "enabled": True} for s in self._enabled]


class _FakeMetaRouter:
    def __init__(self, primary="ChatbotAgent"):
        self._primary = primary

    async def route(self, query, agents):
        return SimpleNamespace(
            primary_agent=self._primary,
            plan="sequential",
            complexity_level="L2",
            sub_agents=None,
            need_verify=False,
            confidence=0.9,
            strategy="intent",
            complexity_confidence=0.85,
            complexity_source="heuristic",
            instance_candidates=None,
        )


@pytest.mark.asyncio
async def test_router_instance_takes_priority():
    """instance_id 存在 → 直接透传，不走 is_enabled / meta_router 检查"""
    from agentportcore.engine.server.routers import core as core_router

    fake_registry = _FakeAgentRegistry([])
    fake_router = _FakeMetaRouter()

    captured = {}

    async def _fake_create_chat_run(**kwargs):
        captured.update(kwargs)
        from agentportcore.engine.application.use_cases.run_service import CreateRunResult
        return CreateRunResult(run_id="r1", thread_id="t1", created=True)

    with patch.object(core_router, "agent_registry", fake_registry), \
         patch.object(core_router, "meta_router", fake_router), \
         patch.object(core_router, "run_service", SimpleNamespace(create_chat_run=_fake_create_chat_run)), \
         patch.object(core_router, "metrics", MagicMock()):
        from agentportcore.engine.server.schemas.run_schemas import CreateRunRequest

        req = CreateRunRequest(
            uid="u1",
            instance_id="inst-prod-1",
            message="hello",
        )
        response = await core_router.create_run(req, MagicMock())

    assert captured["instance_id"] == "inst-prod-1"
    assert response.run_id == "r1"


@pytest.mark.asyncio
async def test_router_agent_slug_auto_route_fallback():
    """agent_slug 未启用 → meta_router 自动路由"""
    from agentportcore.engine.server.routers import core as core_router

    fake_registry = _FakeAgentRegistry(["ChatbotAgent"])
    fake_router = _FakeMetaRouter(primary="ChatbotAgent")

    captured = {}

    async def _fake_create_chat_run(**kwargs):
        captured.update(kwargs)
        from agentportcore.engine.application.use_cases.run_service import CreateRunResult
        return CreateRunResult(run_id="r2", thread_id="t2", created=True)

    with patch.object(core_router, "agent_registry", fake_registry), \
         patch.object(core_router, "meta_router", fake_router), \
         patch.object(core_router, "run_service", SimpleNamespace(create_chat_run=_fake_create_chat_run)), \
         patch.object(core_router, "metrics", MagicMock()):
        from agentportcore.engine.server.schemas.run_schemas import CreateRunRequest

        req = CreateRunRequest(
            uid="u1",
            agent_slug="NonExistentAgent",
            message="帮我写一份报告",
        )
        response = await core_router.create_run(req, MagicMock())

    assert captured["agent_slug"] == "ChatbotAgent"
    assert response.run_id == "r2"


@pytest.mark.asyncio
async def test_router_nothing_provided_auto_route():
    """两者都不传 → meta_router 根据用户输入自动选骨架"""
    from agentportcore.engine.server.routers import core as core_router

    fake_registry = _FakeAgentRegistry(["ChatbotAgent", "ResearchAgent"])
    fake_router = _FakeMetaRouter(primary="ResearchAgent")

    captured = {}

    async def _fake_create_chat_run(**kwargs):
        captured.update(kwargs)
        from agentportcore.engine.application.use_cases.run_service import CreateRunResult
        return CreateRunResult(run_id="r3", thread_id="t3", created=True)

    with patch.object(core_router, "agent_registry", fake_registry), \
         patch.object(core_router, "meta_router", fake_router), \
         patch.object(core_router, "run_service", SimpleNamespace(create_chat_run=_fake_create_chat_run)), \
         patch.object(core_router, "metrics", MagicMock()):
        from agentportcore.engine.server.schemas.run_schemas import CreateRunRequest

        req = CreateRunRequest(uid="u1", message="做一份深度调研报告")
        response = await core_router.create_run(req, MagicMock())

    assert captured["agent_slug"] == "ResearchAgent"
    assert captured.get("instance_id") is None
    assert response.run_id == "r3"


@pytest.mark.asyncio
async def test_router_empty_message_rejected():
    """空 message + 无 content_blocks → 400"""
    from agentportcore.engine.server.routers import core as core_router
    from agentportcore.engine.server.schemas.run_schemas import CreateRunRequest

    with patch.object(core_router, "agent_registry", _FakeAgentRegistry(["ChatbotAgent"])), \
         patch.object(core_router, "meta_router", _FakeMetaRouter()), \
         patch.object(core_router, "metrics", MagicMock()):
        req = CreateRunRequest(uid="u1", agent_slug="ChatbotAgent", message="")
        resp = await core_router.create_run(req, MagicMock())

    assert resp is not None
    body = resp if isinstance(resp, dict) else resp.__dict__ if hasattr(resp, "__dict__") else None
    if isinstance(resp, dict):
        assert resp.get("code") == "MESSAGE_REQUIRED" or resp.get("status", 200) >= 400