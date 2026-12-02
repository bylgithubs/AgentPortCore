from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ResumeResult:
    resumed: bool
    from_checkpoint_id: str | None
    message: str


class RunResumeUseCase:
    """Run 断点续跑用例

    场景：
    1. DAG 执行中途崩溃 → 重启后从最后 checkpoint 继续
    2. 用户主动取消 → 可选择从断点恢复
    3. 长时间运行 Agent → 自动 checkpoint
    """

    def __init__(self) -> None:
        pass

    async def check_resume_capability(self, run: dict) -> ResumeResult:
        if run.get("status") == "completed":
            return ResumeResult(
                resumed=False,
                from_checkpoint_id=None,
                message="Run already completed",
            )
        if not run.get("checkpoint_ref"):
            return ResumeResult(
                resumed=False,
                from_checkpoint_id=None,
                message="No checkpoint available for resume",
            )
        return ResumeResult(
            resumed=True,
            from_checkpoint_id=run.get("checkpoint_ref"),
            message=f"Can resume from checkpoint {run['checkpoint_ref']}",
        )

    async def load_checkpoint_state(self, run: dict) -> dict | None:
        checkpoint_ref = run.get("checkpoint_ref")
        checkpoint_thread_id = run.get("checkpoint_thread_id") or run.get("conversation_thread_id")
        if not checkpoint_ref or not checkpoint_thread_id:
            return None
        try:
            from agentportcore.engine.config.settings import get_settings
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            settings = get_settings()
            db_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
            from agentportcore.engine.infrastructure.postgres.connection import psycopg_async_connect

            conn_str = db_url + "&connect_timeout=10"
            async with await psycopg_async_connect(conn_str) as conn:
                saver = AsyncPostgresSaver(conn)
                return await saver.aget_tuple(config={"configurable": {"thread_id": str(checkpoint_thread_id)}})
        except Exception:
            return None
