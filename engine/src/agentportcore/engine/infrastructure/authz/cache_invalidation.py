from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

AUTHZ_INVALIDATE_CHANNEL = "agentportcore:authz:invalidate"

_subscriber_task: asyncio.Task[Any] | None = None


async def publish_authz_cache_invalidation() -> None:
    """授权关系变更 (grant/revoke/用户身份同步) 后广播, 使各 SDK 实例本地缓存失效 (7.17.4).

    Redis 不可用时优雅降级, 残留不一致受短 TTL 兜底; 单实例部署时为本进程无额外开销.
    """
    from agentportcore.engine.infrastructure.cache import cache_publish

    try:
        await cache_publish(AUTHZ_INVALIDATE_CHANNEL, "invalidate")
    except Exception as exc:
        logger.debug(f"[authz] publish cache invalidation failed: {exc}")


async def subscribe_authz_cache_invalidation(cache: Any) -> None:
    """订阅失效 channel, 收到消息 clear 本地缓存 (幂等, 进程内只启动一个监听任务, 7.17.4)."""
    global _subscriber_task
    if _subscriber_task is not None and not _subscriber_task.done():
        return

    from agentportcore.engine.infrastructure.cache import get_redis

    r = await get_redis()
    if r is None:
        logger.debug("[authz] redis unavailable, skip cache invalidation subscription")
        return

    async def _listen() -> None:
        try:
            pubsub = r.pubsub()
            await pubsub.subscribe(AUTHZ_INVALIDATE_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    try:
                        cache.clear()
                    except Exception:
                        pass
                    logger.debug("[authz] local authz cache invalidated via pubsub")
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug(f"[authz] cache invalidation listener stopped: {exc}")

    _subscriber_task = asyncio.create_task(_listen())
    logger.info("[authz] cache invalidation Pub/Sub listener started")


def reset_cache_invalidation_subscriber() -> None:
    """重置订阅任务状态 (仅测试用)."""
    global _subscriber_task
    _subscriber_task = None
