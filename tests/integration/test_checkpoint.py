import pytest
from agentmesh.engines.langgraph_pg.domain.ports.checkpoint_store import CheckpointStorePort
from agentmesh.engines.langgraph_pg.infrastructure.postgres.checkpoint_store import AsyncPostgresCheckpointStore


def test_checkpoint_store_type():
    store = AsyncPostgresCheckpointStore()
    assert isinstance(store, CheckpointStorePort)
    assert hasattr(store, "save")
    assert hasattr(store, "load")
    assert hasattr(store, "replay")
    assert hasattr(store, "list_checkpoints")


@pytest.mark.asyncio
async def test_checkpoint_store_mock_mode():
    store = AsyncPostgresCheckpointStore()
    store._saver = None
    store._conn = None
    store._backend = "disabled"
    cid = await store.save("thread-1", {"messages": []}, {"source": "test"})
    assert cid == ""
    result = await store.load("thread-1")
    assert result is None
    history = await store.list_checkpoints("thread-1")
    assert history == []
