from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.lease_manager import (
    WORKER_ID,
    mark_run_terminal,
    reconcile_expired_run_leases,
)
from agentportcore.engine.infrastructure.postgres.lease_manager import (
    mark_run_running as _mark,
)
from agentportcore.engine.infrastructure.postgres.models import AgentRun
from loguru import logger


class AsyncioTaskScheduler:
    """自建 asyncio 任务调度器 — 双核心端口-适配器架构 (DCPAA) Layer 3 适配器层出站方向组件。

    设计要点：
    1. 本地内存队列 + PostgreSQL LISTEN/NOTIFY 分布式事件广播
    2. 每 thread_id 独立 FIFO 队列（保持同会话串行语义）
    3. Run 生命周期绑定 asyncio.Task
    4. 继承 attempt ownership + CAS + 幂等收敛核心机制
    """

    def __init__(self) -> None:
        self._running = False
        self._dispatch_task: asyncio.Task | None = None
        self._reconcile_task: asyncio.Task | None = None
        self._pg_listener_task: asyncio.Task | None = None
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._queued_by_thread: dict[str, Any] = {}
        self._task_handler: Any = None
        self._new_run_event: asyncio.Event | None = None
        self._pg_connection: Any = None

    def set_task_handler(self, handler: Any) -> None:
        self._task_handler = handler

    def is_notify_only(self) -> bool:
        settings = get_settings()
        return settings.process_role == "api"

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._new_run_event = asyncio.Event()
        settings = get_settings()

        if self.is_notify_only():
            logger.info(f"AsyncioTaskScheduler started (NOTIFY-ONLY mode, process_role=api), worker_id={WORKER_ID}")
            return

        self._dispatch_task = asyncio.create_task(self._dispatch_loop())
        self._reconcile_task = asyncio.create_task(self._reconcile_loop())
        if getattr(settings, "scheduler_mode", "local") == "distributed":
            self._pg_listener_task = asyncio.create_task(self._pg_notify_listener())
            logger.info(f"AsyncioTaskScheduler started (DISTRIBUTED mode), worker_id={WORKER_ID}")
        else:
            logger.info(f"AsyncioTaskScheduler started (LOCAL mode), worker_id={WORKER_ID}")

    async def stop(self) -> None:
        self._running = False
        for task in (self._dispatch_task, self._reconcile_task, self._pg_listener_task):
            if task is not None:
                task.cancel()
        await asyncio.gather(
            *(t for t in (self._dispatch_task, self._reconcile_task, self._pg_listener_task) if t is not None),
            return_exceptions=True,
        )
        if self._pg_connection is not None:
            with contextlib.suppress(Exception):
                await self._pg_connection.close()
        for task in list(self._active_tasks.values()):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        logger.info("AsyncioTaskScheduler stopped")

    async def submit_run(self, run_id: str) -> bool:
        from collections import deque

        from sqlalchemy import select

        if self.is_notify_only():
            await self.broadcast_new_run(run_id)
            return True

        settings = get_settings()
        max_queue_per_thread = getattr(settings, "max_queue_per_thread", 100)
        max_total_queued = getattr(settings, "max_total_queued", 1000)

        async with db_manager.session() as db:
            result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
            run = result.scalar_one_or_none()
            if run is None:
                return False

            if run.status != "queued":
                return False

            thread_id = run.conversation_thread_id
            queue = self._queued_by_thread.setdefault(thread_id, deque())

            if run_id in queue:
                return True

            if len(queue) >= max_queue_per_thread:
                queue.popleft()
                await self._emit_queue_overflow(
                    run_id=run_id, thread_id=thread_id, reason="per_thread_limit", dropped=1
                )

            total_queued = sum(len(q) for q in self._queued_by_thread.values())
            if total_queued >= max_total_queued:
                oldest_thread = next(iter(self._queued_by_thread))
                dropped_run = self._queued_by_thread[oldest_thread].popleft()
                await self._emit_queue_overflow(run_id=run_id, thread_id=oldest_thread, reason="total_limit", dropped=1)
                logger.warning(
                    f"total queue limit reached ({max_total_queued}), "
                    f"dropped oldest run {dropped_run} from thread {oldest_thread}"
                )

            queue.append(run_id)

        self._notify()
        await self.broadcast_new_run(run_id)
        return True

    async def _emit_queue_overflow(self, *, run_id: str, thread_id: str, reason: str, dropped: int) -> None:
        try:
            from agentportcore.engine.infrastructure.observability.metrics import metrics

            metrics.incr(
                "agentportcore_scheduler_queue_overflow",
                labels={"reason": reason, "thread_id": thread_id[:8] if thread_id else ""},
            )
        except Exception:
            pass
        logger.warning(f"queue overflow: reason={reason}, run_id={run_id}, thread={thread_id}, dropped={dropped}")

    async def broadcast_new_run(self, run_id: str) -> None:
        settings = get_settings()
        if getattr(settings, "scheduler_mode", "local") != "distributed":
            return
        try:
            from sqlalchemy import text

            payload = json.dumps({"event": "new_run", "run_id": run_id, "worker": WORKER_ID})
            async with db_manager.session() as db:
                await db.execute(text("SELECT pg_notify('new_run', :p)"), {"p": payload})
        except Exception as exc:
            logger.warning(f"pg_notify broadcast failed: {exc}")

    def _notify(self) -> None:
        if self._new_run_event:
            self._new_run_event.set()

    async def _dispatch_loop(self) -> None:
        settings = get_settings()
        poll = getattr(settings, "dispatch_poll_interval", 0.5)
        consecutive_errors = 0
        while self._running:
            try:
                await self._dispatch_from_queues()
                consecutive_errors = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    logger.error(f"dispatch loop persistent failure: {exc}", exc_info=True)
                else:
                    logger.warning(f"dispatch loop transient error ({consecutive_errors}/5): {exc}")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._new_run_event.wait() if self._new_run_event else asyncio.sleep(poll),
                    timeout=poll,
                )
            if self._new_run_event:
                self._new_run_event.clear()

    async def _dispatch_from_queues(self) -> None:
        settings = get_settings()
        max_parallel = getattr(settings, "max_parallel_runs", 10)
        for _tk, queue in list(self._queued_by_thread.items()):
            while queue:
                if len(self._active_tasks) >= max_parallel:
                    return
                run_id = queue.popleft()
                if run_id in self._active_tasks:
                    continue
                self._active_tasks[run_id] = asyncio.create_task(self._execute(run_id))

    async def _execute(self, run_id: str) -> None:
        acquired = await _mark(run_id, WORKER_ID)
        if not acquired:
            self._active_tasks.pop(run_id, None)
            return
        try:
            if self._task_handler is None:
                raise RuntimeError("task handler not set")
            await self._task_handler(run_id)
        except asyncio.CancelledError:
            await mark_run_terminal(run_id, "cancelled", worker_id=WORKER_ID)
        except RuntimeError as exc:
            logger.error(f"run {run_id}: fatal error: {exc}", exc_info=True)
            await mark_run_terminal(
                run_id,
                "failed",
                error_type="FatalError",
                error_message=str(exc)[:2000],
                worker_id=WORKER_ID,
            )
        except Exception as exc:
            logger.exception(f"run {run_id}: handler raised {type(exc).__name__}: {exc}")
            await mark_run_terminal(
                run_id,
                "failed",
                error_type=type(exc).__name__,
                error_message=str(exc)[:2000],
                worker_id=WORKER_ID,
            )
        finally:
            self._active_tasks.pop(run_id, None)

    async def _reconcile_loop(self) -> None:
        settings = get_settings()
        interval = getattr(settings, "reconciliation_interval_seconds", 30)
        while self._running:
            try:
                await asyncio.sleep(interval)
                await reconcile_expired_run_leases()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.error("reconcile loop error", exc_info=True)

    async def _pg_notify_listener(self) -> None:
        settings = get_settings()
        reconnect_attempt = 0
        while self._running:
            try:
                db_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
                from agentportcore.engine.infrastructure.postgres.connection import asyncpg_connect

                conn = await asyncpg_connect(db_url)
                self._pg_connection = conn
                reconnect_attempt = 0
                await conn.add_listener("new_run", self._on_pg_notify)
                logger.info("PostgreSQL LISTEN/NOTIFY listener connected")
                while self._running:
                    await asyncio.sleep(60)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not self._running:
                    break
                reconnect_attempt += 1
                backoff = min(2**reconnect_attempt, 60)
                logger.warning(f"pg_listener error (attempt={reconnect_attempt}), reconnecting in {backoff}s: {exc}")
                self._pg_connection = None
                await asyncio.sleep(backoff)

    def _on_pg_notify(self, conn: Any, pid: int, channel: str, payload: str) -> None:
        try:
            import json

            data = json.loads(payload) if payload else {}
            if data.get("worker") == WORKER_ID:
                return
            run_id = data.get("run_id")
            if run_id:
                asyncio.get_event_loop().create_task(self.submit_run(run_id))
        except Exception as exc:
            logger.warning(f"pg_notify handler error: {exc}")

    def stats(self) -> dict[str, Any]:
        settings = get_settings()
        total = sum(len(q) for q in self._queued_by_thread.values())
        max_queue_per_thread = getattr(settings, "max_queue_per_thread", 100)
        max_total_queued = getattr(settings, "max_total_queued", 1000)
        thread_full = {tid: len(q) for tid, q in self._queued_by_thread.items() if len(q) >= max_queue_per_thread * 0.8}
        return {
            "active_tasks": len(self._active_tasks),
            "max_parallel": getattr(settings, "max_parallel_runs", 10),
            "queued_total": total,
            "max_total_queued": max_total_queued,
            "queued_utilization_pct": round(total / max(max_total_queued, 1) * 100, 1),
            "queued_threads": len(self._queued_by_thread),
            "max_queue_per_thread": max_queue_per_thread,
            "threads_near_full": len(thread_full),
            "worker_id": WORKER_ID,
            "running": self._running,
            "pg_listener_connected": self._pg_connection is not None,
        }


scheduler = AsyncioTaskScheduler()
