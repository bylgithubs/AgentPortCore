"""PgCheckpointBackend LangGraph BaseCheckpointSaver 接口单测."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture
def pg_backend():
    from agentportcore.engine.infrastructure.checkpoint.pg_backend import PgCheckpointBackend

    backend = PgCheckpointBackend()
    backend._use_pg = False
    return backend


@pytest.mark.asyncio
async def test_aget_tuple_fallback_to_memory(pg_backend):
    result = await pg_backend.aget_tuple({"configurable": {"thread_id": "t-001"}})
    assert result is None


@pytest.mark.asyncio
async def test_aput_triggers_save(pg_backend):
    with patch.object(pg_backend, "save", new_callable=AsyncMock) as mock_save:
        mock_save.return_value = None
        config = {"configurable": {"thread_id": "t-002"}}
        checkpoint = {"values": {"key": "value"}}
        result = await pg_backend.aput(config, checkpoint, metadata={}, new_versions={})
        mock_save.assert_awaited_once()
        call_kwargs = mock_save.call_args.kwargs
        assert call_kwargs["thread_id"] == "t-002"
        assert call_kwargs["full"] is True
        assert result == config


@pytest.mark.asyncio
async def test_aget_tuple_triggers_load(pg_backend):
    fake_state = {"wave_0": {"node_a": {"status": "done"}}}
    with patch.object(pg_backend, "load", new_callable=AsyncMock) as mock_load:
        mock_load.return_value = fake_state
        config = {"configurable": {"thread_id": "t-003", "checkpoint_id": "cp-1"}}
        result = await pg_backend.aget_tuple(config)
        mock_load.assert_awaited_once_with(thread_id="t-003", checkpoint_id="cp-1")
        assert result.checkpoint == fake_state


@pytest.mark.asyncio
async def test_aput_without_thread_id_skips_save(pg_backend):
    with patch.object(pg_backend, "save", new_callable=AsyncMock) as mock_save:
        config = {"configurable": {}}
        result = await pg_backend.aput(config, {"values": {}})
        mock_save.assert_not_called()
        assert result == config


@pytest.mark.asyncio
async def test_put_delegates_to_aput(pg_backend):
    with patch.object(pg_backend, "aput", new_callable=AsyncMock) as mock_aput:
        mock_aput.return_value = {"configurable": {"thread_id": "t-004"}}
        result = await pg_backend.put({"configurable": {"thread_id": "t-004"}}, {})
        mock_aput.assert_awaited_once()
        assert result["configurable"]["thread_id"] == "t-004"


@pytest.mark.asyncio
async def test_aget_delegates_to_aget_tuple(pg_backend):
    from langgraph.checkpoint.base import CheckpointTuple

    fake_state = {"values": {"k": "v"}}
    fake_tuple = CheckpointTuple(
        config={"configurable": {}},
        checkpoint=fake_state,
        metadata={},
        parent_config=None,
        pending_writes=[],
    )
    with patch.object(pg_backend, "aget_tuple", new_callable=AsyncMock) as mock_aget:
        mock_aget.return_value = fake_tuple
        result = await pg_backend.aget({"configurable": {}})
        assert result == fake_state


@pytest.mark.asyncio
async def test_pg_langgraph_methods_smoke(pg_backend):
    methods = [
        "aget_tuple", "aput", "put", "get_tuple", "get", "aget",
        "get_next_version", "alist", "list",
        "aput_writes", "put_writes", "aget_writes",
        "adelete_thread", "delete_thread",
    ]
    for m in methods:
        assert callable(getattr(pg_backend, m)), f"{m} not callable"
    ver = pg_backend.get_next_version(None)
    assert isinstance(ver, str) and len(ver) == 16


