from __future__ import annotations

from loguru import logger


async def init_database() -> None:
    from agentmesh.engine.infrastructure.postgres.database import db_manager

    await db_manager.ensure_initialized()

    from agentmesh.engine.application.deps import init_deps
    from agentmesh.engine.infrastructure.webhook import register_webhook_bridge

    init_deps()
    register_webhook_bridge()
    logger.info("Application deps initialized (lazy init guard: all repositories, gateways, adapters wired)")

    try:
        from agentmesh.engine.server.startup.knowledge import init_knowledge_extensions

        await init_knowledge_extensions()
        logger.info("pgvector extension verified")
    except Exception as exc:
        logger.warning(f"pgvector extension not available, vector search disabled: {exc}")
