from __future__ import annotations

from loguru import logger


async def shutdown_all() -> None:
    from agenthexcore.engine.domain.services.agent_market import agent_market
    from agenthexcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler
    from agenthexcore.engine.infrastructure.observability.otel_tracer import tracer
    from agenthexcore.engine.infrastructure.postgres.database import db_manager

    try:
        await agent_market.shutdown()
    except Exception as exc:
        logger.debug(f"agent_market shutdown error: {exc}")

    await scheduler.stop()

    try:
        from agenthexcore.engine.infrastructure.federation import p2p_router as p2p

        await p2p.stop()
    except Exception as exc:
        logger.debug(f"P2P router stop error: {exc}")
    except ImportError:
        pass

    try:
        from agenthexcore.engine.infrastructure.federation import gateway as federation_gw

        await federation_gw.stop()
    except Exception as exc:
        logger.debug(f"Federation gateway stop error: {exc}")
    except ImportError:
        pass

    tracer.flush()
    await db_manager.close()
