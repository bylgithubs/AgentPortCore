from __future__ import annotations

import uuid

import pytest


@pytest.mark.asyncio
async def test_in_memory_saver_save_list_load():
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import StateGraph

    saver = InMemorySaver()

    def node_a(state):
        return {"value": state.get("value", 0) + 1}

    def node_b(state):
        return {"value": state.get("value", 0) * 2}

    g = StateGraph(dict)
    g.add_node("a", node_a)
    g.add_node("b", node_b)
    g.set_entry_point("a")
    g.add_edge("a", "b")
    g.set_finish_point("b")

    compiled = g.compile(checkpointer=saver)

    thread_id = f"mem-{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": thread_id}}

    r1 = await compiled.ainvoke({"value": 0}, config=config)
    assert r1 == {"value": 2}, f"expect {{'value': 2}}, got {r1}"

    r2 = await compiled.ainvoke({"value": 5}, config=config)
    assert r2 == {"value": 12}, f"expect {{'value': 12}}, got {r2}"

    tuples = [t async for t in saver.alist(config)]
    assert len(tuples) >= 2, f"expected >=2 checkpoints, got {len(tuples)}"

    loaded = await saver.aget_tuple(config)
    assert loaded is not None


@pytest.mark.asyncio
async def test_checkpoint_store_memory_fallback_roundtrip():
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.checkpoint_store import AsyncPostgresCheckpointStore

    store = AsyncPostgresCheckpointStore()
    await store.setup()
    assert store.backend in ("memory", "postgres"), f"unexpected backend: {store.backend}"
    saver = store.get_langgraph_saver()
    assert saver is not None, "saver should be available (memory fallback at minimum)"

    thread_id = f"fallback-{uuid.uuid4().hex[:8]}"
    cid = await store.save(
        thread_id,
        {"messages": [{"role": "user", "content": "hello"}]},
        {"source": "test", "author": "unit"},
    )

    if cid != "":
        loaded = await store.load(thread_id)
        assert loaded is not None, "should load checkpoint back"

    history = await store.list_checkpoints(thread_id, limit=10)
    assert isinstance(history, list)


@pytest.mark.asyncio
async def test_runtime_compile_uses_checkpointer():
    from agentmesh.engines.langgraph_pg.infrastructure.execution.langgraph_runtime import LangGraphExecutionRuntime
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import StateGraph

    saver = InMemorySaver()
    rt = LangGraphExecutionRuntime(checkpointer=saver)
    assert rt._checkpointer is saver

    def echo(state):
        return {"echo": state.get("input", "")}

    g = StateGraph(dict)
    g.add_node("echo", echo)
    g.set_entry_point("echo")
    g.set_finish_point("echo")

    thread_id = f"rt-{uuid.uuid4().hex[:8]}"
    result = await rt.execute(g, {"input": "hi"}, thread_id=thread_id)
    assert "echo" in result
    assert result["echo"] == "hi"

    config = {"configurable": {"thread_id": thread_id}}
    tuples = [t async for t in saver.alist(config)]
    assert len(tuples) >= 1, f"expected >=1 checkpoint saved by runtime, got {len(tuples)}"
