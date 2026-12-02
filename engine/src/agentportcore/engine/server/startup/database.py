from __future__ import annotations

from loguru import logger


async def init_database() -> None:
    from agentportcore.engine.infrastructure.postgres.database import db_manager

    await db_manager.ensure_initialized()

    from agentportcore.engine.application.deps import init_deps
    from agentportcore.engine.infrastructure.webhook import register_webhook_bridge

    init_deps()
    register_webhook_bridge()
    logger.info("Application deps initialized (lazy init guard: all repositories, gateways, adapters wired)")

    try:
        from agentportcore.engine.server.startup.knowledge import init_knowledge_extensions

        await init_knowledge_extensions()
        logger.info("ParadeDB vector + pg_search extensions verified")
    except Exception as exc:
        logger.warning(f"ParadeDB knowledge extensions not available, vector search disabled: {exc}")

    try:
        from agentportcore.engine.server.startup.init_users import init_default_users

        await init_default_users()
    except Exception as exc:
        logger.warning(f"Default users initialization failed: {exc}")
