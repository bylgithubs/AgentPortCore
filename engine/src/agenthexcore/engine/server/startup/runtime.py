from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger
from sqlalchemy import select

if TYPE_CHECKING:
    from agenthexcore.engine.config.settings import Settings


async def _recover_running_dags() -> None:
    from agenthexcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler
    from agenthexcore.engine.infrastructure.postgres.dag_persistence import reconcile_stale_runs, recover_dag_run
    from agenthexcore.engine.infrastructure.postgres.database import db_manager
    from agenthexcore.engine.infrastructure.postgres.models import AgentRun

    async with db_manager.read_session() as db:
        result = await db.execute(
            select(AgentRun.id).where(
                AgentRun.status == "running",
                AgentRun.lease_expires_at.isnot(None),
            )
        )
        running_ids = [row[0] for row in result.all()]

    for rid in running_ids:
        recovery = await recover_dag_run(rid)
        if recovery.get("can_recover"):
            logger.warning(
                f"run {rid}: {recovery['completed_nodes']} completed, {len(recovery['pending_nodes'])} pending, rescheduling"
            )
            await scheduler.submit_run(rid)

    reconciled = await reconcile_stale_runs()
    if reconciled:
        logger.warning(f"reconcile: {len(reconciled)} stale runs recovered")


async def init_runtime(settings: Settings, *, is_worker: bool) -> None:
    if not is_worker:
        logger.info("process_role=api: skipping scheduler, DAG recovery, federation")
        return

    from agenthexcore.engine.application.use_cases.run_executor import execute_run
    from agenthexcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler

    if settings.dag_recovery_on_startup:
        await _recover_running_dags()

    scheduler.set_task_handler(execute_run)
    await scheduler.start()

    try:
        from agenthexcore.engine.infrastructure.federation import gateway as federation_gw

        await federation_gw.start()
    except Exception as exc:
        logger.warning(f"Federation gateway start failed: {exc}")
    try:
        from agenthexcore.engine.infrastructure.federation import p2p_router as p2p

        await p2p.start()
    except Exception as exc:
        logger.warning(f"P2P router start failed: {exc}")
