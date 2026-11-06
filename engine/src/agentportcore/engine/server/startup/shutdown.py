from __future__ import annotations

from loguru import logger


async def shutdown_all() -> None:
    try:
        from agentportcore.engine.domain.stable.services.agent_market import agent_market

        await agent_market.shutdown()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"agent_market shutdown error: {exc}")

    try:
        from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler

        await scheduler.stop()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"scheduler stop error: {exc}")

    try:
        from agentportcore.engine.infrastructure.federation import p2p_router as p2p

        await p2p.stop()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"P2P router stop error: {exc}")

    try:
        from agentportcore.engine.infrastructure.federation import gateway as federation_gw

        await federation_gw.stop()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"Federation gateway stop error: {exc}")

    try:
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer

        tracer.flush()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"tracer flush error: {exc}")

    try:
        import asyncio

        from agentportcore.engine.server.startup.runtime import _JANITOR_TASKS
        for task in _JANITOR_TASKS:
            task.cancel()
        if _JANITOR_TASKS:
            await asyncio.gather(*_JANITOR_TASKS, return_exceptions=True)
        _JANITOR_TASKS.clear()
    except Exception as exc:
        logger.debug(f"checkpoint janitor cleanup error: {exc}")

    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager

        await db_manager.close()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"db_manager close error: {exc}")

    try:
        from agentportcore.engine.planning import store_factory

        await store_factory.shutdown_store()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"store_factory shutdown error: {exc}")
