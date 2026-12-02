"""PgRedisRelay 独立 Sidecar 部署入口 — 实施方案6.5.

用法: python -m agentportcore.engine.config_loader.pg_redis_relay

PG LISTEN/NOTIFY → Relay 进程转发 → Redis Pub/Sub → Worker L1 缓存失效.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "src"))

from agentportcore.engine.config_loader.pg_redis_relay import PgRedisRelay

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("pg_redis_relay")


async def main() -> None:
    pg_dsn = os.environ.get("PG_DSN") or os.environ.get(
        "AGENTPORTCORE_DATABASE_URL",
        "postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore",
    )
    redis_url = os.environ.get("REDIS_URL") or "redis://localhost:6379/0"

    relay = PgRedisRelay(pg_dsn=pg_dsn, redis_url=redis_url)
    logger.info(f"PgRedisRelay starting: PG={pg_dsn[:40]}... Redis={redis_url}")

    await relay.start()
    logger.info("PgRedisRelay started ✅")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: stop.set())

    await stop.wait()
    logger.info("PgRedisRelay shutting down...")
    await relay.stop()
    logger.info("PgRedisRelay stopped")


if __name__ == "__main__":
    asyncio.run(main())
