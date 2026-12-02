from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.run_context import RunContext as _RunContextBase
from agentportcore.engine.infrastructure.postgres.database import db_manager, utc_now
from agentportcore.engine.infrastructure.postgres.models import TERMINAL_RUN_STATUSES, AgentRun
from loguru import logger
from sqlalchemy import func, select, update

WORKER_ID = f"worker-{uuid.uuid4().hex}"


class RunErrorType(StrEnum):
    RETRYABLE = "retryable"
    NON_RETRYABLE = "non_retryable"
    RUNTIME_CLEANUP_PENDING = "runtime_cleanup_pending"


class RetryableRunError(Exception):
    def __init__(self, message: str, *, max_retries: int = 2):
        super().__init__(message)
        self.max_retries = max_retries


class NonRetryableRunError(Exception):
    pass


class RuntimeCleanupPendingError(RetryableRunError):
    def __init__(self, message: str):
        super().__init__(message, max_retries=3)


@dataclass
class TerminalTransition:
    status: str | None = None
    changed: bool = False


@dataclass
class RunContext(_RunContextBase):
    _cancel_task: asyncio.Task | None = None
    _heartbeat_task: asyncio.Task | None = None
    _heartbeat_failures: int = 0

    async def start(self) -> None:
        get_settings()
        if self._cancel_task is None:
            self._cancel_task = asyncio.create_task(self._watch_cancel())
        if self._heartbeat_task is None:
            self._heartbeat_task = asyncio.create_task(self._heartbeat())

    async def close(self) -> None:
        for task in (self._cancel_task, self._heartbeat_task):
            if task is not None:
                task.cancel()
        if self._cancel_task or self._heartbeat_task:
            await asyncio.gather(
                *(t for t in (self._cancel_task, self._heartbeat_task) if t is not None),
                return_exceptions=True,
            )
        self._cancel_task = None
        self._heartbeat_task = None

    async def wait_cancelled(self) -> None:
        await self.cancel_event.wait()

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set() or self.lease_lost

    async def _watch_cancel(self) -> None:
        settings = get_settings()
        while not self.cancel_event.is_set():
            try:
                cancelled = await self._check_cancel()
            except Exception:
                logger.error(f"cancel check failed: run={self.run_id}", exc_info=True)
                self.cancel_event.set()
                return
            if cancelled:
                self.cancel_event.set()
                return
            try:
                await asyncio.wait_for(
                    self.cancel_event.wait(),
                    timeout=settings.run_durable_cancel_poll_seconds,
                )
            except TimeoutError:
                continue

    async def _check_cancel(self) -> bool:
        async with db_manager.read_session() as db:
            result = await db.execute(select(AgentRun.cancel_requested).where(AgentRun.id == self.run_id))
            row = result.scalar_one_or_none()
            return bool(row)

    @staticmethod
    def _cfg_int(settings: Any, name: str, default: int) -> int:
        val = getattr(settings, name, default)
        return val if isinstance(val, int) else default

    @staticmethod
    def _cfg_float(settings: Any, name: str, default: float) -> float:
        val = getattr(settings, name, default)
        return val if isinstance(val, (int, float)) else default

    def _record_heartbeat_metrics(self, *, success: bool, latency_ms: float) -> None:
        try:
            from agentportcore.engine.application.deps import metrics

            metrics.observe("agentportcore_run_heartbeat_duration_ms", latency_ms)
            if success:
                metrics.incr("agentportcore_run_heartbeat_success")
            else:
                metrics.incr("agentportcore_run_heartbeat_failure")
        except Exception:
            pass

    async def _heartbeat(self) -> None:
        settings = get_settings()
        max_failures = max(self._cfg_int(settings, "run_heartbeat_max_failures", 2), 1)
        base_retry = max(self._cfg_float(settings, "run_heartbeat_retry_base_seconds", 1.0), 0.1)
        max_consecutive = max(self._cfg_int(settings, "run_heartbeat_max_consecutive_failures", 3), 1)

        while not self.cancel_event.is_set():
            await asyncio.sleep(settings.run_heartbeat_seconds)
            if self.cancel_event.is_set():
                return

            renewed = False
            lease_gone = False
            t0 = time.monotonic()
            last_exc: Exception | None = None

            for attempt in range(max_failures + 1):
                try:
                    renewed = await renew_run_lease(self.run_id, self.worker_id)
                    if renewed:
                        break
                    lease_gone = True
                except Exception as exc:
                    last_exc = exc
                    logger.error(
                        f"heartbeat lease error: run={self.run_id} attempt={attempt + 1}/{max_failures + 1} err={exc}",
                        exc_info=True,
                    )

                if attempt < max_failures:
                    backoff = base_retry * (2**attempt)
                    await asyncio.sleep(backoff)

            latency_ms = (time.monotonic() - t0) * 1000
            self._record_heartbeat_metrics(success=renewed, latency_ms=latency_ms)

            if renewed:
                self._heartbeat_failures = 0
                if last_exc is not None:
                    logger.info(
                        f"heartbeat recovered after transient error: run={self.run_id}, latency_ms={latency_ms:.0f}"
                    )
            elif lease_gone:
                logger.warning(
                    f"heartbeat lease gone (run status changed or stolen): "
                    f"run={self.run_id}, worker={self.worker_id}, latency_ms={latency_ms:.0f}"
                )
                self.lease_lost = True
                self.cancel_event.set()
                return
            else:
                self._heartbeat_failures += 1
                if self._heartbeat_failures >= max_consecutive:
                    logger.warning(
                        f"heartbeat lease lost after {self._heartbeat_failures} consecutive failures "
                        f"(threshold={max_consecutive}): "
                        f"run={self.run_id}, worker={self.worker_id}, latency_ms={latency_ms:.0f}"
                    )
                    self.lease_lost = True
                    self.cancel_event.set()
                    return
                logger.warning(
                    f"heartbeat lease transient failure {self._heartbeat_failures}/{max_consecutive}: "
                    f"run={self.run_id}, worker={self.worker_id}, latency_ms={latency_ms:.0f}"
                )


async def mark_run_running(run_id: str, worker_id: str) -> bool:
    """原子 CAS 抢占: UPDATE ... WHERE status='queued' + rowcount==1

    多 worker 同时 poll 同一个 queued run 时，只有第一个成功。
    select-then-update 有竞态窗口，这里用 SQL 原子更新消除。

    注意: lease_expires_at 使用 PostgreSQL NOW() 计算，避免 Python 端
    生成 naive datetime 写入 TIMESTAMPTZ 列时被会话时区错误解释。
    """
    settings = get_settings()
    now = utc_now()
    async with db_manager.session() as db:
        result = await db.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id, AgentRun.status == "queued")
            .values(
                status="running",
                owner_worker_id=worker_id,
                lease_expires_at=func.now() + timedelta(seconds=settings.run_lease_seconds),
                started_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            try:
                from agentportcore.engine.application.deps import metrics

                metrics.incr("lease_conflict", labels={"phase": "acquire"})
            except Exception:
                pass
            return False
        run = (await db.execute(select(AgentRun).where(AgentRun.id == run_id))).scalar_one_or_none()
        if run:
            history = list(run.execution_history or [])
            history.append(
                {
                    "attempt_no": len(history) + 1,
                    "worker_id": worker_id,
                    "started_at": now.isoformat(),
                }
            )
            run.execution_history = history
        return True


async def renew_run_lease(run_id: str, worker_id: str) -> bool:
    """原子续约: UPDATE ... WHERE owner_worker_id=worker_id AND status='running'

    如果 run 已被别的 worker 抢走或已变 terminal，rowcount!=1 返回 False。

    注意: lease_expires_at 使用 PostgreSQL NOW() 计算，与 mark_run_running
    保持一致，避免时区漂移导致租约被误判过期。
    """
    settings = get_settings()
    async with db_manager.session() as db:
        result = await db.execute(
            update(AgentRun)
            .where(
                AgentRun.id == run_id,
                AgentRun.owner_worker_id == worker_id,
                AgentRun.status == "running",
            )
            .values(lease_expires_at=func.now() + timedelta(seconds=settings.run_lease_seconds))
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1


async def release_run_lease_for_retry(run_id: str, worker_id: str) -> bool:
    async with db_manager.session() as db:
        result = await db.execute(
            select(AgentRun).where(
                AgentRun.id == run_id,
                AgentRun.owner_worker_id == worker_id,
            )
        )
        run = result.scalar_one_or_none()
        if run is None:
            return False
        run.owner_worker_id = None
        run.lease_expires_at = None
        run.status = "queued"
        descendants = await db.execute(
            select(AgentRun).where(AgentRun.created_by_run_id == run_id, AgentRun.status.notin_(TERMINAL_RUN_STATUSES))
        )
        for d in descendants.scalars().all():
            d.cancel_requested = True
        return True


async def mark_run_terminal(
    run_id: str,
    status: str,
    *,
    error_type: str | None = None,
    error_message: str | None = None,
    token_usage: dict | None = None,
    output_preview: str | None = None,
    worker_id: str | None = None,
) -> TerminalTransition:
    now = utc_now()
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
        run = result.scalar_one_or_none()
        if run is None:
            return TerminalTransition(status=None, changed=False)
        if run.status in TERMINAL_RUN_STATUSES:
            return TerminalTransition(status=run.status, changed=False)
        if worker_id and run.owner_worker_id and run.owner_worker_id != worker_id:
            return TerminalTransition(status=run.status, changed=False)

        old_status = run.status
        run.status = status
        run.owner_worker_id = None
        run.lease_expires_at = None
        run.finished_at = now
        run.error_type = error_type
        run.error_message = error_message
        if token_usage:
            run.token_usage = token_usage

        history = list(run.execution_history or [])
        if history:
            history[-1]["outcome"] = status
            history[-1]["finished_at"] = now.isoformat()
            history[-1]["error_type"] = error_type
            history[-1]["error_message"] = error_message
        run.execution_history = history

        tree = dict(run.execution_tree or {})
        tree.setdefault("run_id", run.id)
        tree["status"] = status
        tree["finished_at"] = now.isoformat()
        tree["output_preview"] = (output_preview or "")[:500]
        tree["children"] = await _collect_children_status(db, run.id)
        run.execution_tree = tree

        descendants = await db.execute(
            select(AgentRun).where(AgentRun.created_by_run_id == run_id, AgentRun.status.notin_(TERMINAL_RUN_STATUSES))
        )
        for d in descendants.scalars().all():
            d.status = "cancelled"
            d.cancel_requested = True
            d.finished_at = now
            d.execution_history = [
                *list(d.execution_history or []),
                {"outcome": "cancelled_by_parent", "finished_at": now.isoformat()},
            ]

        if run.created_by_run_id and run.parent_thread_id:
            await _update_parent_tree(db, run.created_by_run_id, run.id, status, output_preview)

        changed = old_status != status

        if changed:
            try:
                from agentportcore.engine.application.deps import event_bus

                event_type_map = {
                    "completed": "run_completed",
                    "failed": "run_failed",
                    "cancelled": "run_cancelled",
                    "interrupted": "run_interrupted",
                }
                ev_type = event_type_map.get(status, f"run_{status}")
                duration_ms = None
                if getattr(run, "started_at", None) is not None:
                    duration_ms = int((now - run.started_at).total_seconds() * 1000)
                await event_bus.publish(
                    run_id,
                    event_type=ev_type,
                    payload={
                        "run_id": run.id,
                        "status": status,
                        "error_type": error_type,
                        "error_message": error_message,
                        "output_preview": tree.get("output_preview", ""),
                        "duration_ms": duration_ms,
                    },
                    thread_id=run.conversation_thread_id if hasattr(run, "conversation_thread_id") else None,
                )
            except Exception as exc:
                logger.debug(f"event_bus publish skipped for {run_id}: {exc}")

        return TerminalTransition(status=run.status, changed=changed)


async def _collect_children_status(db, parent_run_id: str) -> list[dict]:
    result = await db.execute(select(AgentRun).where(AgentRun.created_by_run_id == parent_run_id))
    children_info = []
    for child in result.scalars().all():
        children_info.append(
            {
                "run_id": child.id,
                "agent_slug": child.agent_slug,
                "status": child.status,
                "run_type": child.run_type,
            }
        )
    return children_info


async def _update_parent_tree(
    db, parent_run_id: str, child_run_id: str, status: str, output_preview: str | None
) -> None:
    result = await db.execute(select(AgentRun).where(AgentRun.id == parent_run_id))
    parent = result.scalar_one_or_none()
    if parent is None:
        return
    tree = dict(parent.execution_tree or {})
    children = tree.setdefault("children", [])
    updated = False
    for i, c in enumerate(children):
        if c.get("run_id") == child_run_id:
            children[i] = {**c, "status": status, "output_preview": (output_preview or "")[:500]}
            updated = True
            break
    if not updated:
        children.append({"run_id": child_run_id, "status": status, "output_preview": (output_preview or "")[:500]})
    parent.execution_tree = tree


async def increment_run_attempt(run_id: str) -> int:
    async with db_manager.session() as db:
        result = await db.execute(select(AgentRun).where(AgentRun.id == run_id))
        run = result.scalar_one_or_none()
        if run is None:
            return 0
        history = list(run.execution_history or [])
        current_attempt_no = history[-1].get("attempt_no", 0) if history else 0
        return current_attempt_no


async def reconcile_expired_run_leases() -> list[str]:
    """收敛过期租约: 将其他 worker 持有的、已过期的 running run 重置为 queued。

    使用 PostgreSQL NOW() 比较，与 mark_run_running/renew_run_lease 的
    func.now() 保持同一时钟，避免 Python/PG 时区差异导致误判。

    附加 grace period: 只重置过期超过 30s 的 run，留给正在心跳的 worker
    一个续约窗口，避免心跳与 reconcile 的竞态。
    """
    grace_seconds = 30
    reconciled: list[str] = []
    async with db_manager.session() as db:
        result = await db.execute(
            select(AgentRun).where(
                AgentRun.status == "running",
                AgentRun.lease_expires_at.isnot(None),
                AgentRun.lease_expires_at < func.now() - timedelta(seconds=grace_seconds),
            )
        )
        expired_runs = result.scalars().all()
        for run in expired_runs:
            if run.owner_worker_id != WORKER_ID:
                result = await db.execute(
                    update(AgentRun)
                    .where(
                        AgentRun.id == run.id,
                        AgentRun.status == "running",
                        AgentRun.owner_worker_id == run.owner_worker_id,
                    )
                    .values(
                        status="queued",
                        owner_worker_id=None,
                        lease_expires_at=None,
                    )
                    .execution_options(synchronize_session=False)
                )
                if result.rowcount == 1:
                    reconciled.append(run.id)
    if reconciled:
        logger.warning(f"reconciled {len(reconciled)} expired run leases: {reconciled}")
        try:
            from agentportcore.engine.application.deps import metrics

            metrics.incr("agentportcore_run_lease_reconciled", labels={"count": str(len(reconciled))})
        except Exception:
            pass
    return reconciled


async def fetch_next_queued_run(
    max_attempts: int = 3,
    base_delay: float = 0.1,
) -> AgentRun | None:
    """Fetch next queued run with bounded CAS retry.

    First CAS failure means another worker grabbed it — exponential backoff
    avoids the thundering herd on poll loops.
    """
    utc_now()
    for attempt in range(max_attempts):
        async with db_manager.session() as db:
            result = await db.execute(
                select(AgentRun).where(AgentRun.status == "queued").order_by(AgentRun.created_at.asc()).limit(1)
            )
            run = result.scalar_one_or_none()
            if run is None:
                return None
        acquired = await mark_run_running(run.id, WORKER_ID)
        if acquired:
            return run
        if attempt < max_attempts - 1:
            await asyncio.sleep(base_delay * (2**attempt))
    return None
