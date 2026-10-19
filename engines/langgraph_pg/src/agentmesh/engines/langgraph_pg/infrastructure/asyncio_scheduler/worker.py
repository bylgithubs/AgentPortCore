from __future__ import annotations

import asyncio

import contextlib

from loguru import logger


class WorkerDispatchLoop:
    """Worker dispatch loop：pop_next_run → RunExecutor.execute。

    独立于 API server 的后台 dispatch 循环。API server 只需 submit_run() 入队，
    Worker 在后台持续消费队列 + DB scan，执行完成后自动清理。

    设计：单实例单 loop（多副本由 PG lease_manager 防重）。
    """

    def __init__(self, poll_interval: float = 0.5):
        self._poll_interval = poll_interval
        self._running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("[WorkerDispatchLoop] started")

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        logger.info("[WorkerDispatchLoop] stopped")

    async def _loop(self) -> None:
        from agentmesh.engines.langgraph_pg.application.deps import get_executor, get_scheduler

        while self._running:
            try:
                scheduler = get_scheduler()
                executor = get_executor()

                run_id = await scheduler.pop_next_run()
                if run_id is None:
                    await asyncio.sleep(self._poll_interval)
                    continue

                logger.info(f"[WorkerDispatchLoop] executing {run_id}")
                await executor.execute(run_id)

            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.error(f"[WorkerDispatchLoop] error: {e}")
                await asyncio.sleep(1.0)
