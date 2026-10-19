from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from agentmesh.engines.langgraph_pg.application.deps import (
    get_event_bus,
    get_run_repository,
    get_scheduler,
)
from loguru import logger

if TYPE_CHECKING:
    from agentmesh.contracts.run import RunRequest


class CreateRunUseCase:
    """创建 Run 完整链路。

    1. repo.create_run() — 写 DB，初始状态 queued
    2. event_bus.publish(run_queued) — 通知前端
    3. scheduler.submit_run() — 提交到调度器（本地 asyncio.Queue + PG NOTIFY 广播）
    """

    def __init__(self):
        self.repo = get_run_repository()
        self.scheduler = get_scheduler()
        self.event_bus = get_event_bus()

    async def execute(self, request: RunRequest) -> dict:
        run_id = uuid.uuid4().hex

        run = await self.repo.create_run(
            run_id=run_id,
            conversation_thread_id=request.conversation_thread_id,
            uid=request.uid,
            agent_slug=request.agent_slug,
            input_payload=request.input or {},
            project_id=request.project_id,
            max_retries=request.max_retries,
            parent_run_id=request.parent_run_id,
            parent_thread_id=request.parent_thread_id,
        )

        await self.event_bus.publish(
            run_id=run_id,
            event_type="run_queued",
            payload={"agent_slug": request.agent_slug, "thread_id": request.conversation_thread_id},
            thread_id=request.conversation_thread_id,
        )

        await self.scheduler.submit_run(run_id)

        logger.info(f"Run queued: {run_id} (agent={request.agent_slug}, thread={request.conversation_thread_id})")

        return run
