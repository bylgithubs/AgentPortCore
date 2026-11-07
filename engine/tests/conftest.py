from __future__ import annotations

import os

os.environ.setdefault("AGENTPORTCORE_DB_URL", "postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore")
os.environ.setdefault("AGENTPORTCORE_ENABLE_SUPERVISOR_LOOP", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_PATCH_APPLICATOR_V2", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_REFLECTION_DATABASE", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_OTEL_FULL_CHAIN", "true")


import pytest


@pytest.fixture(autouse=True)
def _reset_graph_registry():
    """Reset cross-test global caches that bind to event loops.

    Two global caches leak event-loop-bound resources across async tests:

    1. graph_registry caches CompiledStateGraph instances whose LLM nodes hold
       httpx async clients bound to the loop that built them.
    2. langchain_openai's _cached_async_httpx_client is @lru_cache'd, so the
       httpx AsyncClient created in the first test is reused by every later
       test. That client's connection pool binds to the first test's loop,
       raising "Event loop is closed" once that loop is torn down.

    Clearing both before each test restores isolation.
    """
    from agentportcore.engine.agents.base import graph_registry

    graph_registry.reset()

    try:
        from langchain_openai.chat_models import _client_utils

        for _cached in (
            "_cached_async_httpx_client",
            "_cached_sync_httpx_client",
        ):
            fn = getattr(_client_utils, _cached, None)
            if fn is not None and hasattr(fn, "cache_clear"):
                fn.cache_clear()
    except Exception:
        pass

    yield
