from __future__ import annotations

from loguru import logger


async def shutdown_all() -> None:
    from agentmesh.engine.domain.services.agent_market import agent_market
    from agentmesh.engine.infrastructure.asyncio_scheduler.scheduler import scheduler
    from agentmesh.engine.infrastructure.observability.otel_tracer import tracer
    from agentmesh.engine.infrastructure.postgres.database import db_manager

    try:
        await agent_market.shutdown()
    except Exception as exc:
        logger.debug(f"agent_market shutdown error: {exc}")

    await scheduler.stop()

    try:
        from agentmesh.engine.infrastructure.federation import p2p_router as p2p

        await p2p.stop()
    except Exception as exc:
        logger.debug(f"P2P router stop error: {exc}")
    except ImportError:
        pass

    try:
        from agentmesh.engine.infrastructure.federation import gateway as federation_gw

        await federation_gw.stop()
    except Exception as exc:
        logger.debug(f"Federation gateway stop error: {exc}")
    except ImportError:
        pass

    tracer.flush()
    await db_manager.close()
