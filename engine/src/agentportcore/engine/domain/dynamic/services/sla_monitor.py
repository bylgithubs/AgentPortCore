"""Phase 2 (Workflow-Led): SLA 后台守护节点.

主 Workflow 的 sla_monitor 在 trigger 时启动后台定时任务，closure 时停止。
超时发 wf.{run_id}.sla.timeout 事件，并向当前执行节点发中断信号。
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Literal

from loguru import logger


@dataclass
class SlaConfig:
    deadline: float | None = None
    timeout_seconds: int | None = None
    on_timeout: Literal["degrade", "terminate"] = "degrade"
    check_interval: float = 1.0

    def resolved_deadline(self) -> float | None:
        if self.deadline is not None:
            return self.deadline
        if self.timeout_seconds is not None:
            return time.time() + self.timeout_seconds
        return None


class SlaMonitor:
    """SLA 后台守护 — trigger 启动, closure 停止."""

    def __init__(self, run_id: str, sla_config: SlaConfig):
        self._run_id = run_id
        self._config = sla_config
        self._task: asyncio.Task | None = None
        self._expired = False
        self._stopped = False
        self._degraded = False
        self._deadline: float | None = None

    @property
    def expired(self) -> bool:
        return self._expired

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def degraded(self) -> bool:
        return self._degraded

    async def start(self) -> None:
        self._deadline = self._config.resolved_deadline()
        if self._deadline is None:
            logger.debug(f"[SlaMonitor] run={self._run_id} no deadline configured, skip")
            return
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._watch())
        logger.info(
            f"[SlaMonitor] run={self._run_id} started, "
            f"deadline={self._deadline:.1f}, action={self._config.on_timeout}"
        )

    async def stop(self) -> None:
        self._stopped = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info(f"[SlaMonitor] run={self._run_id} stopped")

    async def _watch(self) -> None:
        try:
            while not self._expired and not self._stopped:
                if self._deadline is not None and time.time() > self._deadline:
                    self._expired = True
                    await self._on_timeout()
                    return
                await asyncio.sleep(self._config.check_interval)
        except asyncio.CancelledError:
            pass

    async def _on_timeout(self) -> None:
        logger.warning(
            f"[SlaMonitor] run={self._run_id} SLA timeout, "
            f"action={self._config.on_timeout}"
        )
        try:
            from agentportcore.engine.application.deps import event_bus
            from agentportcore.engine.infrastructure.audit.audit_logger import audit_logger

            await event_bus.publish(
                self._run_id,
                "wf.sla.timeout",
                {
                    "deadline": self._deadline,
                    "action": self._config.on_timeout,
                    "run_id": self._run_id,
                },
                namespace="wf",
            )
            audit_logger.log(
                actor_id="system",
                action="sla_timeout",
                resource_type="run",
                resource_id=self._run_id,
                metadata={
                    "on_timeout": self._config.on_timeout,
                    "deadline": self._deadline,
                },
            )
        except Exception as exc:
            logger.debug(f"[SlaMonitor] timeout event publish failed: {exc}")

        if self._config.on_timeout == "terminate":
            try:
                await self._interrupt_run()
            except Exception as exc:
                logger.debug(f"[SlaMonitor] interrupt failed: {exc}")
        else:
            # degrade 语义: 中断动态编排 (停止未完成节点), 但不把 run 标记为失败终态;
            # 主路径将切换简化模板 / 复用已完成节点产出降级结果, closure 标记 degraded.
            self._degraded = True
            try:
                await self._request_degrade()
            except Exception as exc:
                logger.debug(f"[SlaMonitor] degrade request failed: {exc}")

    async def _interrupt_run(self) -> None:
        try:
            from agentportcore.engine.application.deps import run_repository

            await run_repository.cancel_run(self._run_id)
            run = await run_repository.get(self._run_id)
            if run is not None and getattr(run, "status", None) not in (
                "cancelled",
                "completed",
                "failed",
            ):
                await run_repository.update_status(self._run_id, "sla_timeout")
        except Exception:
            pass

    async def _request_degrade(self) -> None:
        """degrade 模式: 请求中断动态编排, 但不把 run 标记为失败终态.

        仅设置 cancel_requested, 让执行循环停止调度未完成节点;
        run 状态保持 running, 由主路径产出降级结果后标记 completed/degraded.
        """
        try:
            from agentportcore.engine.application.deps import run_repository

            await run_repository.cancel_run(self._run_id)
        except Exception:
            pass


_sla_monitors: dict[str, SlaMonitor] = {}


def get_sla_monitor(run_id: str) -> SlaMonitor | None:
    return _sla_monitors.get(run_id)


def register_sla_monitor(run_id: str, monitor: SlaMonitor) -> None:
    _sla_monitors[run_id] = monitor


def unregister_sla_monitor(run_id: str) -> None:
    _sla_monitors.pop(run_id, None)
