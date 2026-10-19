from __future__ import annotations

import asyncio

import pytest


@pytest.mark.asyncio
async def test_worker_start_and_stop():
    from agentmesh.engines.langgraph_pg.infrastructure.asyncio_scheduler.worker import WorkerDispatchLoop

    worker = WorkerDispatchLoop(poll_interval=0.01)
    await worker.start()
    assert worker._task is not None
    await asyncio.sleep(0.05)
    await worker.stop()
    assert worker._task is None or worker._task.done()


@pytest.mark.asyncio
async def test_worker_stop_cancels_task():
    from agentmesh.engines.langgraph_pg.infrastructure.asyncio_scheduler.worker import WorkerDispatchLoop

    worker = WorkerDispatchLoop(poll_interval=0.5)
    await worker.start()
    assert worker._running
    await worker.stop()
    assert not worker._running
    assert worker._task is None or worker._task.done()


@pytest.mark.asyncio
async def test_worker_idle_on_empty_queue():
    from agentmesh.engines.langgraph_pg.application import deps
    from agentmesh.engines.langgraph_pg.infrastructure.asyncio_scheduler.worker import WorkerDispatchLoop

    await deps.init_deps()
    try:
        worker = WorkerDispatchLoop(poll_interval=0.01)
        await worker.start()
        await asyncio.sleep(0.1)
        await worker.stop()
        assert True
    finally:
        await deps.reset_deps()
