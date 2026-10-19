from __future__ import annotations

from agentmesh.engines.langgraph_pg.infrastructure.postgres.run_repository import PostgresRunRepository
from agentmesh.shared.database.pool import get_async_session_factory


class PostgresSecurityGateway:
    """四层安全闸门抽象实现。"""

    def __init__(self):
        self.factory = get_async_session_factory()
        self.run_repo = PostgresRunRepository()

    async def verify_four_layer_gate(self, uid: str, project_id: int | None, thread_id: str, run_id: str) -> bool:
        run = await self.run_repo.get_run(run_id)
        if not run:
            return False

        # Layer 1: conversation 一致性
        if run["conversation_thread_id"] != thread_id:
            return False

        # Layer 2: uid 一致性
        if run["uid"] != uid:
            return False

        # Layer 3: project 一致性
        if project_id is not None and run.get("project_id") != project_id:
            return False

        # Layer 4: cancel_requested 拦截
        return not run.get("cancel_requested")
