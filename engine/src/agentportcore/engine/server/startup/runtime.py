from __future__ import annotations

# ★ Phase 32: SettingsCombo 校验 (延迟到 init_runtime 内执行)
from typing import TYPE_CHECKING

from loguru import logger
from sqlalchemy import select

if TYPE_CHECKING:
    from agentportcore.engine.config.settings import Settings


async def _recover_running_dags() -> None:
    from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler
    from agentportcore.engine.infrastructure.postgres.dag_persistence import reconcile_stale_runs, recover_dag_run
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AgentRun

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


_JANITOR_TASKS: list = []

async def init_runtime(settings: Settings, *, is_worker: bool) -> None:
    # ★ Phase 32: Settings 组合合法性校验
    try:
        from agentportcore.engine.config.settings_priority import validate_settings_combo
        combo = {
            "enable_pregel_execution": getattr(settings, "enable_pregel_execution", False),
            "enable_a2a_standard": getattr(settings, "enable_a2a_standard", False),
            "enable_reflection_database": getattr(settings, "enable_reflection_database", False),
            "enable_otel_full_chain": getattr(settings, "enable_otel_full_chain", False),
            "enable_cognitive_reflection": getattr(settings, "enable_cognitive_reflection", False),
            "enable_patch_unification": getattr(settings, "enable_patch_unification", False),
            "enable_v3_console": getattr(settings, "enable_v3_console", False),
            "enable_supervisor_loop": getattr(settings, "enable_supervisor_loop", False),
            "enable_batch_replanner": getattr(settings, "enable_batch_replanner", False),
            "enable_causal_graph": getattr(settings, "enable_causal_graph", False),
            "enable_federation_plan_dispatch": getattr(settings, "enable_federation_plan_dispatch", False),
        }
        warnings = validate_settings_combo(**combo)
        if warnings:
            for w in warnings:
                logger.warning("[Phase 32 SettingsCombo] %s", w)
        enabled_count = sum(1 for v in combo.values() if v)
        if enabled_count > 0:
            logger.info("[Phase 32 SettingsCombo] 组合校验通过 (开启 %d 个开关)", enabled_count)
    except Exception as exc:
        logger.debug("Phase 32 SettingsCombo check skipped: %s", exc)

    try:
        from agentportcore.engine.config_loader import ConfigDomainLoaderV5
        cl = ConfigDomainLoaderV5()
        all_cfg = await cl.load_all()
        groups = list(all_cfg.keys()) if isinstance(all_cfg, dict) else []
        logger.info(f"[v20] ConfigDomainLoaderV5 preloaded: {len(groups)} groups ({', '.join(groups[:6])}{'...' if len(groups) > 6 else ''})")
    except Exception as exc:
        logger.warning(f"[v20] ConfigDomainLoaderV5 preload skipped: {exc}")

    if settings.checkpoint_enabled:
        try:
            from agentportcore.engine.infrastructure.checkpoint.pg_backend import pg_checkpoint_backend

            await pg_checkpoint_backend.initialize()
            janitor_task = await pg_checkpoint_backend.start_janitor_loop(
                ttl_seconds=settings.checkpoint_ttl_days * 86400,
                keep_per_thread=settings.checkpoint_keep_per_thread,
                interval_seconds=settings.checkpoint_janitor_interval_minutes * 60,
            )
            _JANITOR_TASKS.append(janitor_task)
            logger.info(
                f"Checkpoint janitor started: TTL={settings.checkpoint_ttl_days}d, "
                f"keep={settings.checkpoint_keep_per_thread}/thread, "
                f"interval={settings.checkpoint_janitor_interval_minutes}min"
            )
        except Exception as exc:
            logger.warning(f"Checkpoint janitor start failed: {exc}")

    try:
        from agentportcore.engine.planning.tool_health import get_tool_health_checker

        checker = get_tool_health_checker()
        await checker.start()
        _JANITOR_TASKS.append(checker)
        logger.info("ToolHealthChecker started")
    except Exception as exc:
        logger.warning(f"ToolHealthChecker start failed: {exc}")

    try:
        from agentportcore.engine.infrastructure.checkpoint.retention import start_janitor_loop as start_ckpt_retention

        ckpt_retention_task = await start_ckpt_retention()
        _JANITOR_TASKS.append(ckpt_retention_task)
        logger.info("Checkpoint retention janitor started")
    except Exception as exc:
        logger.warning(f"Checkpoint retention janitor start failed: {exc}")

    try:
        from agentportcore.engine.infrastructure.audit.data_retention import start_janitor_loop as start_data_retention

        data_retention_task = await start_data_retention()
        _JANITOR_TASKS.append(data_retention_task)
        logger.info("Data retention janitor started")
    except Exception as exc:
        logger.warning(f"Data retention janitor start failed: {exc}")

    try:
        from agentportcore.engine.agents.memory.maintenance import start_janitor_loop as start_memory_maintenance

        memory_maint_task = await start_memory_maintenance()
        _JANITOR_TASKS.append(memory_maint_task)
        logger.info("Memory maintenance janitor started")
    except Exception as exc:
        logger.warning(f"Memory maintenance janitor start failed: {exc}")

    if settings.enable_runtime_registry:
        try:
            import asyncio

            from agentportcore.engine.agents.registry import agent_registry
            hb_task = asyncio.create_task(
                agent_registry.start_heartbeat_loop(
                    interval_seconds=settings.agent_heartbeat_interval_seconds
                )
            )
            _JANITOR_TASKS.append(hb_task)
            logger.info(f"Phase 4: Agent auto-heartbeat loop started (interval={settings.agent_heartbeat_interval_seconds}s)")
        except Exception as exc:
            logger.warning(f"Agent heartbeat loop start failed: {exc}")

    if not is_worker:
        logger.info("process_role=api: skipping scheduler, DAG recovery, federation")
        return

    from agentportcore.engine.application.use_cases.run_executor import execute_run
    from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler

    if settings.dag_recovery_on_startup:
        await _recover_running_dags()

    scheduler.set_task_handler(execute_run)
    await scheduler.start()

    try:
        from agentportcore.engine.infrastructure.federation import gateway as federation_gw

        await federation_gw.start()
    except Exception as exc:
        logger.warning(f"Federation gateway start failed: {exc}")
    try:
        from agentportcore.engine.infrastructure.federation import p2p_router as p2p

        await p2p.start()
    except Exception as exc:
        logger.warning(f"P2P router start failed: {exc}")

    try:
        from agentportcore.engine.config_loader import start_pg_hotloader

        hotloader_task = await start_pg_hotloader(settings.database_url)
        if hotloader_task:
            _JANITOR_TASKS.append(hotloader_task)
            logger.info("[ConfigLoader] hotloader started ✅")
    except Exception as exc:
        logger.warning(f"[ConfigLoader] hotloader start failed: {exc}")

    try:
        from agentportcore.engine.config_loader import PgRedisRelay
        pg_dsn = getattr(settings, "database_url", "")
        if "+" in pg_dsn.split("://", 1)[0]:
            pg_dsn = pg_dsn.split("://", 1)[0].split("+", 1)[0] + "://" + pg_dsn.split("://", 1)[1]
        relay = PgRedisRelay(
            pg_dsn=pg_dsn,
            redis_url=getattr(settings, "redis_url", "redis://localhost:6379"),
        )
        await relay.start()
        _JANITOR_TASKS.append(relay)
        logger.info("[v20] PgRedisRelay started ✅ (PG→Redis Pub/Sub 二级失效)")
    except Exception as exc:
        logger.warning(f"[v20] PgRedisRelay start skipped: {exc}")

    try:
        from agentportcore.engine.federation import FederationRegistry
        reg = FederationRegistry()
        await reg.start()
        _JANITOR_TASKS.append(reg)
        logger.info("[v20] FederationRegistry started ✅")
    except Exception as exc:
        logger.warning(f"[v20] FederationRegistry start skipped: {exc}")

    try:
        from agentportcore.engine.application import deps
        _pl = deps.plan_learning
        if _pl is not None:
            await _pl.start()
            logger.info("[实施方案5.4] PlanLearningMiddleware flush loop started ✅")
    except Exception as exc:
        logger.warning(f"[实施方案5.4] PlanLearningMiddleware start skipped: {exc}")