from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.infrastructure.postgres.lease_manager import (
    RunContext,
    TerminalTransition,
    fetch_next_queued_run,
    increment_run_attempt,
    mark_run_running,
    mark_run_terminal,
    reconcile_expired_run_leases,
    release_run_lease_for_retry,
    renew_run_lease,
)


def _make_session_mock(run=None, *, rowcount=1, runs=None):
    """构造一个 mock async session，execute 返回可控 result."""
    result = MagicMock()
    result.rowcount = rowcount
    result.scalar_one_or_none = MagicMock(return_value=run)
    scalars = MagicMock()
    scalars.all = MagicMock(return_value=runs or [])
    result.scalars = MagicMock(return_value=scalars)

    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)
    return session, result


def _session_ctx(session):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=session)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx


def _mock_run(
    *,
    run_id="run-1",
    status="queued",
    owner_worker_id=None,
    lease_expires_at=None,
    execution_history=None,
    execution_tree=None,
    created_by_run_id=None,
    parent_thread_id=None,
    error_type=None,
    error_message=None,
):
    run = MagicMock()
    run.id = run_id
    run.status = status
    run.owner_worker_id = owner_worker_id
    run.lease_expires_at = lease_expires_at
    run.execution_history = execution_history or []
    run.execution_tree = execution_tree or {}
    run.created_by_run_id = created_by_run_id
    run.parent_thread_id = parent_thread_id
    run.error_type = error_type
    run.error_message = error_message
    run.agent_slug = "test_agent"
    run.run_type = "chat"
    run.conversation_thread_id = "thread-1"
    run.cancel_requested = False
    run.finished_at = None
    run.started_at = None
    run.token_usage = {}
    return run


@pytest.mark.asyncio
async def test_mark_run_running_cas_success():
    run = _mock_run(run_id="r1", status="queued")
    session, result = _make_session_mock(run=run, rowcount=1)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings") as mock_settings, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        settings = MagicMock()
        settings.run_lease_seconds = 30
        mock_settings.return_value = settings
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        ok = await mark_run_running("r1", "worker-1")

    assert ok is True
    assert session.execute.await_count == 2


@pytest.mark.asyncio
async def test_mark_run_running_cas_failure_when_already_taken():
    run = _mock_run(run_id="r1", status="queued")
    session, result = _make_session_mock(run=run, rowcount=0)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings") as mock_settings, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        settings = MagicMock()
        settings.run_lease_seconds = 30
        mock_settings.return_value = settings
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        ok = await mark_run_running("r1", "worker-1")

    assert ok is False


@pytest.mark.asyncio
async def test_renew_run_lease_success():
    session, result = _make_session_mock(rowcount=1)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings") as mock_settings, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        settings = MagicMock()
        settings.run_lease_seconds = 30
        mock_settings.return_value = settings
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        ok = await renew_run_lease("r1", "worker-1")

    assert ok is True


@pytest.mark.asyncio
async def test_renew_run_lease_fails_when_run_reassigned():
    session, result = _make_session_mock(rowcount=0)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings") as mock_settings, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        settings = MagicMock()
        settings.run_lease_seconds = 30
        mock_settings.return_value = settings
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        ok = await renew_run_lease("r1", "worker-1")

    assert ok is False


@pytest.mark.asyncio
async def test_release_run_lease_for_retry_success():
    run = _mock_run(run_id="r1", status="running", owner_worker_id="worker-1")
    session, result = _make_session_mock(run=run)
    session.execute = AsyncMock(return_value=result)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db:
        mock_db.session.return_value = _session_ctx(session)

        ok = await release_run_lease_for_retry("r1", "worker-1")

    assert ok is True
    assert run.owner_worker_id is None
    assert run.lease_expires_at is None
    assert run.status == "queued"


@pytest.mark.asyncio
async def test_release_run_lease_for_retry_run_not_found():
    session, result = _make_session_mock(run=None)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db:
        mock_db.session.return_value = _session_ctx(session)

        ok = await release_run_lease_for_retry("r1", "worker-1")

    assert ok is False


@pytest.mark.asyncio
async def test_reconcile_expired_run_leases_requeues_stolen_runs():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    expired_run = _mock_run(
        run_id="r-stolen",
        status="running",
        owner_worker_id="dead-worker",
        lease_expires_at=now - timedelta(seconds=10),
    )
    session, result = _make_session_mock(runs=[expired_run], rowcount=1)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now", return_value=now), \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.WORKER_ID", "alive-worker"):
        mock_db.session.return_value = _session_ctx(session)

        reconciled = await reconcile_expired_run_leases()

    assert reconciled == ["r-stolen"]


@pytest.mark.asyncio
async def test_reconcile_expired_run_leases_skips_own_runs():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    own_run = _mock_run(
        run_id="r-own",
        status="running",
        owner_worker_id="self-worker",
        lease_expires_at=now - timedelta(seconds=10),
    )
    session, result = _make_session_mock(runs=[own_run], rowcount=1)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now", return_value=now), \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.WORKER_ID", "self-worker"):
        mock_db.session.return_value = _session_ctx(session)

        reconciled = await reconcile_expired_run_leases()

    assert reconciled == []


@pytest.mark.asyncio
async def test_mark_run_terminal_from_running():
    run = _mock_run(run_id="r1", status="running", owner_worker_id="worker-1")
    session, result = _make_session_mock(run=run)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        transition = await mark_run_terminal("r1", "completed", worker_id="worker-1")

    assert isinstance(transition, TerminalTransition)
    assert transition.status == "completed"
    assert transition.changed is True
    assert run.owner_worker_id is None


@pytest.mark.asyncio
async def test_mark_run_terminal_already_terminal_no_change():
    run = _mock_run(run_id="r1", status="completed")
    session, result = _make_session_mock(run=run)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        transition = await mark_run_terminal("r1", "failed", worker_id="worker-1")

    assert transition.changed is False


@pytest.mark.asyncio
async def test_mark_run_terminal_run_not_found():
    session, result = _make_session_mock(run=None)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        transition = await mark_run_terminal("r1", "completed")

    assert transition.status is None
    assert transition.changed is False


@pytest.mark.asyncio
async def test_mark_run_terminal_worker_mismatch_rejected():
    run = _mock_run(run_id="r1", status="running", owner_worker_id="worker-1")
    session, result = _make_session_mock(run=run)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        transition = await mark_run_terminal("r1", "completed", worker_id="worker-2")

    assert transition.changed is False


@pytest.mark.asyncio
async def test_run_context_is_cancelled_when_lease_lost():
    ctx = RunContext(run_id="r1", worker_id="w1")
    assert ctx.is_cancelled() is False
    ctx.lease_lost = True
    assert ctx.is_cancelled() is True


@pytest.mark.asyncio
async def test_fetch_next_queued_run_success():
    run = _mock_run(run_id="r-next", status="queued")
    session, result = _make_session_mock(run=run, rowcount=1)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.mark_run_running", new=AsyncMock(return_value=True)) as mock_mark, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        fetched = await fetch_next_queued_run()

    assert fetched is not None
    assert fetched.id == "r-next"
    assert mock_mark.await_count == 1


@pytest.mark.asyncio
async def test_fetch_next_queued_run_empty_queue():
    session, result = _make_session_mock(run=None)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        fetched = await fetch_next_queued_run()

    assert fetched is None


@pytest.mark.asyncio
async def test_fetch_next_queued_run_cas_lost_then_retry():
    run = _mock_run(run_id="r-contended", status="queued")
    session, result = _make_session_mock(run=run, rowcount=1)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.mark_run_running", new=AsyncMock(side_effect=[False, True])) as mock_mark, \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.utc_now") as mock_now:
        mock_db.session.return_value = _session_ctx(session)
        mock_now.return_value = datetime(2026, 1, 1, tzinfo=UTC)

        fetched = await fetch_next_queued_run(max_attempts=3)

    assert fetched is not None
    assert mock_mark.await_count == 2


@pytest.mark.asyncio
async def test_increment_run_attempt_returns_history_last():
    run = _mock_run(run_id="r1", execution_history=[{"attempt_no": 2}])
    session, result = _make_session_mock(run=run)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db:
        mock_db.session.return_value = _session_ctx(session)

        attempt = await increment_run_attempt("r1")

    assert attempt == 2


@pytest.mark.asyncio
async def test_increment_run_attempt_no_run():
    session, result = _make_session_mock(run=None)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db:
        mock_db.session.return_value = _session_ctx(session)

        attempt = await increment_run_attempt("r1")

    assert attempt == 0


@pytest.mark.asyncio
async def test_run_context_heartbeat_lease_lost_sets_cancel():
    ctx = RunContext(run_id="r1", worker_id="w1")
    settings = MagicMock()
    settings.run_heartbeat_seconds = 0.01
    settings.run_heartbeat_max_failures = 1
    settings.run_heartbeat_retry_base_seconds = 0.01

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings", return_value=settings), \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.renew_run_lease", new=AsyncMock(return_value=False)):
        await ctx.start()
        try:
            await asyncio.wait_for(ctx.cancel_event.wait(), timeout=2.0)
        except TimeoutError:
            pass
        await ctx.close()

    assert ctx.lease_lost is True
    assert ctx.cancel_event.is_set()


@pytest.mark.asyncio
async def test_run_context_heartbeat_success_keeps_lease():
    ctx = RunContext(run_id="r1", worker_id="w1")
    settings = MagicMock()
    settings.run_heartbeat_seconds = 0.01
    settings.run_heartbeat_max_failures = 3
    settings.run_heartbeat_retry_base_seconds = 0.01

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings", return_value=settings), \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.renew_run_lease", new=AsyncMock(return_value=True)):
        await ctx.start()
        await asyncio.sleep(0.1)
        await ctx.close()

    assert ctx.lease_lost is False


@pytest.mark.asyncio
async def test_run_context_watch_cancel_triggers_on_db_flag():
    ctx = RunContext(run_id="r1", worker_id="w1")
    settings = MagicMock()
    settings.run_durable_cancel_poll_seconds = 0.01
    settings.run_heartbeat_seconds = 100
    settings.run_heartbeat_max_failures = 3
    settings.run_heartbeat_retry_base_seconds = 0.01

    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=True)
    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)

    with patch("agentportcore.engine.infrastructure.postgres.lease_manager.get_settings", return_value=settings), \
         patch("agentportcore.engine.infrastructure.postgres.lease_manager.db_manager") as mock_db:
        mock_db.read_session.return_value = _session_ctx(session)
        await ctx.start()
        try:
            await asyncio.wait_for(ctx.cancel_event.wait(), timeout=2.0)
        except TimeoutError:
            pass
        await ctx.close()

    assert ctx.cancel_event.is_set()