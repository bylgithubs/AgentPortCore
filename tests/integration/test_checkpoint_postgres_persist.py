from __future__ import annotations

import uuid

import pytest


@pytest.mark.asyncio
async def test_postgres_saver_direct_aput_via_store_save():
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.checkpoint_store import AsyncPostgresCheckpointStore

    store = AsyncPostgresCheckpointStore()
    await store.setup()
    if store.backend != "postgres":
        pytest.skip(f"Postgres checkpoint not available (backend={store.backend})")

    thread_id = f"pg-direct-{uuid.uuid4().hex[:8]}"
    cid = await store.save(
        thread_id,
        {"messages": [{"role": "user", "content": "persist me"}]},
        {"source": "pg-test-direct"},
        new_versions={},
    )
    assert cid != "", f"expect non-empty checkpoint_id, got '{cid}'"

    loaded = await store.load(thread_id)
    assert loaded is not None, "should load checkpoint back from Postgres"
    assert loaded.checkpoint["v"] == 4
    assert loaded.checkpoint["id"] == cid


@pytest.mark.asyncio
async def test_runtime_injects_pg_saver():
    from agentmesh.engines.langgraph_pg.infrastructure.execution.langgraph_runtime import LangGraphExecutionRuntime
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.checkpoint_store import AsyncPostgresCheckpointStore
    from langgraph.graph import StateGraph

    store = AsyncPostgresCheckpointStore()
    await store.setup()
    if store.backend != "postgres":
        pytest.skip(f"Postgres checkpoint not available (backend={store.backend})")

    thread_id = f"pg-runtime-{uuid.uuid4().hex[:8]}"
    rt = LangGraphExecutionRuntime(checkpointer=store.get_langgraph_saver())

    def echo(state):
        return {"echo": state.get("input", "")}

    g = StateGraph(dict)
    g.add_node("echo", echo)
    g.set_entry_point("echo")
    g.set_finish_point("echo")

    result = await rt.execute(g, {"input": "pg-hi"}, thread_id=thread_id)
    assert result["echo"] == "pg-hi"

    history = await store.list_checkpoints(thread_id)
    assert len(history) >= 1
