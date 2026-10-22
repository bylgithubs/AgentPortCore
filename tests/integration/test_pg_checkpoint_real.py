"""PgCheckpointBackend 真实 Postgres E2E 测试.

需要: docker compose up postgres  (localhost:5432)
跳过条件: Postgres 连接失败时自动 skip.
"""
import asyncio
import os
import uuid

import pytest

AGENTPORTCORE_DB_URL = os.environ.get(
    "AGENTPORTCORE_DB_URL",
    "postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore",
)


async def _check_pg_available() -> bool:
    try:
        import asyncpg
        url = AGENTPORTCORE_DB_URL.replace("postgresql+asyncpg://", "postgresql://")
        conn = await asyncpg.connect(url)
        await conn.execute("SELECT 1")
        await conn.close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.asyncio


async def test_pg_checkpoint_real_save_load():
    if not await _check_pg_available():
        pytest.skip("Postgres not available")

    from agentportcore.engine.infrastructure.checkpoint.pg_backend import PgCheckpointBackend

    backend = PgCheckpointBackend()
    backend._use_pg = True
    tid = f"e2e-{uuid.uuid4().hex[:8]}"

    state = {"wave_0": {"node_a": {"status": "done", "result": 42}}}
    await backend.save(thread_id=tid, state=state, full=True)

    loaded = await backend.load(thread_id=tid)
    assert loaded is not None
    assert loaded["wave_0"]["node_a"]["result"] == 42

    info = await backend.info(thread_id=tid)
    assert info["thread_id"] == tid

    await backend.delete_thread(thread_id=tid)


async def test_pg_langgraph_aput_aget_tuple_real():
    if not await _check_pg_available():
        pytest.skip("Postgres not available")

    from agentportcore.engine.infrastructure.checkpoint.pg_backend import PgCheckpointBackend

    backend = PgCheckpointBackend()
    backend._use_pg = True
    tid = f"lg-{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": tid}}

    checkpoint = {"values": {"agent": "langgraph"}}
    result_config = await backend.aput(config, checkpoint, metadata={}, new_versions={})
    assert result_config == config

    result = await backend.aget_tuple(config)
    assert result is not None
    assert result.checkpoint["values"]["agent"] == "langgraph"

    await backend.delete_thread(thread_id=tid)


async def test_pg_direct_stategraph_checkpoint():
    """PgCheckpointBackend 作为 StateGraph checkpointer — 执行后验证 checkpoint 持久化."""
    if not await _check_pg_available():
        pytest.skip("Postgres not available")

    from langgraph.graph import StateGraph, END
    from typing import TypedDict

    from agentportcore.engine.infrastructure.checkpoint.pg_backend import PgCheckpointBackend

    class S(TypedDict):
        count: int

    def inc(state: S) -> S:
        return {"count": state["count"] + 1}

    pg = PgCheckpointBackend()
    pg._use_pg = True

    builder = StateGraph(S)
    builder.add_node("inc", inc)
    builder.set_entry_point("inc")
    builder.add_edge("inc", END)
    graph = builder.compile(checkpointer=pg)

    tid = f"sg-{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": tid}}

    result = await graph.ainvoke({"count": 0}, config)
    assert result["count"] == 1

    # 验证 PgCheckpointBackend 里真有 checkpoint
    loaded = await pg.load(thread_id=tid)
    assert loaded is not None
    info = await pg.info(thread_id=tid)
    assert info["checkpoint_count"] >= 1
    assert info["use_pg"] is True

    await pg.delete_thread(thread_id=tid)
