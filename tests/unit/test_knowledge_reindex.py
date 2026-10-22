from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _consume_coroutine(coro, **kwargs):
    try:
        coro.close()
    except Exception:
        pass
    return MagicMock()


@pytest.mark.asyncio
async def test_submit_reindex_kb_not_found():
    from agentportcore.engine.infrastructure.knowledge import reindex

    fake_kb = None
    mock_db = MagicMock()
    mock_db.get = AsyncMock(return_value=fake_kb)
    mock_session_ctx = MagicMock()
    mock_session_ctx.__aenter__ = AsyncMock(return_value=mock_db)
    mock_session_ctx.__aexit__ = AsyncMock(return_value=None)

    with patch("agentportcore.engine.infrastructure.postgres.database.db_manager") as mock_dm:
        mock_dm.session.return_value = mock_session_ctx
        with pytest.raises(ValueError, match="not found"):
            await reindex.submit_reindex(kb_id="missing", uid="u")


@pytest.mark.asyncio
async def test_submit_reindex_success_with_model_change():
    from agentportcore.engine.infrastructure.knowledge import reindex

    fake_kb = MagicMock()
    fake_kb.embedding_model = "old-model"
    mock_db = MagicMock()
    mock_db.get = AsyncMock(return_value=fake_kb)
    mock_session_ctx = MagicMock()
    mock_session_ctx.__aenter__ = AsyncMock(return_value=mock_db)
    mock_session_ctx.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("agentportcore.engine.infrastructure.postgres.database.db_manager") as mock_dm,
        patch("agentportcore.engine.infrastructure.postgres.models.KnowledgeReindexTask") as mock_task_cls,
        patch("agentportcore.engine.infrastructure.knowledge.reindex.safe_create_task", side_effect=_consume_coroutine) as mock_create_task,
    ):
        mock_dm.session.return_value = mock_session_ctx
        result = await reindex.submit_reindex(kb_id="kb1", uid="u1", new_embedding_model="new-model")

    assert result["kb_id"] == "kb1"
    assert result["status"] == "PENDING"
    assert "task_id" in result
    assert fake_kb.embedding_model == "new-model"
    mock_task_cls.assert_called_once()
    kwargs = mock_task_cls.call_args.kwargs
    assert kwargs["kb_id"] == "kb1"
    assert kwargs["old_model"] == "old-model"
    assert kwargs["new_model"] == "new-model"
    mock_create_task.assert_called_once()


@pytest.mark.asyncio
async def test_submit_reindex_success_no_model_change():
    from agentportcore.engine.infrastructure.knowledge import reindex

    fake_kb = MagicMock()
    fake_kb.embedding_model = "same-model"
    mock_db = MagicMock()
    mock_db.get = AsyncMock(return_value=fake_kb)
    mock_session_ctx = MagicMock()
    mock_session_ctx.__aenter__ = AsyncMock(return_value=mock_db)
    mock_session_ctx.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("agentportcore.engine.infrastructure.postgres.database.db_manager") as mock_dm,
        patch("agentportcore.engine.infrastructure.postgres.models.KnowledgeReindexTask"),
        patch("agentportcore.engine.infrastructure.knowledge.reindex.safe_create_task", side_effect=_consume_coroutine),
    ):
        mock_dm.session.return_value = mock_session_ctx
        result = await reindex.submit_reindex(kb_id="kb1", uid="u1")

    assert result["status"] == "PENDING"
    assert fake_kb.embedding_model == "same-model"


@pytest.mark.asyncio
async def test_get_reindex_status_not_found():
    from agentportcore.engine.infrastructure.knowledge import reindex

    with patch.object(reindex, "_load_task_row", AsyncMock(return_value=None)):
        result = await reindex.get_reindex_status("nonexistent")
    assert result is None


@pytest.mark.asyncio
async def test_get_reindex_status_found_with_progress():
    from agentportcore.engine.infrastructure.knowledge import reindex

    fake_row = MagicMock()
    fake_row.id = "task-1"
    fake_row.kb_id = "kb-1"
    fake_row.uid = "u-1"
    fake_row.status = "RUNNING"
    fake_row.old_model = "old"
    fake_row.new_model = "new"
    fake_row.total_chunks = 100
    fake_row.processed_chunks = 42
    fake_row.failed_chunks = 0
    fake_row.error_message = None
    fake_row.started_at = None
    fake_row.finished_at = None

    with patch.object(reindex, "_load_task_row", AsyncMock(return_value=fake_row)):
        result = await reindex.get_reindex_status("task-1")

    assert result is not None
    assert result["task_id"] == "task-1"
    assert result["status"] == "RUNNING"
    assert result["progress_pct"] == 42

    fake_row.total_chunks = 0
    with patch.object(reindex, "_load_task_row", AsyncMock(return_value=fake_row)):
        result = await reindex.get_reindex_status("task-1")
    assert result is not None
    assert result["progress_pct"] == 0.0
