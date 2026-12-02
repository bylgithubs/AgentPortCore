from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from loguru import logger

_redis_client: Any = None
_pubsub_task: asyncio.Task | None = None
_local_cache: dict[str, tuple[Any, float]] = {}


async def get_redis() -> Any | None:
    global _redis_client
    if _redis_client is not None:
        try:
            await _redis_client.ping()
            return _redis_client
        except Exception:
            _redis_client = None

    try:
        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        redis_url = s.redis_url
    except Exception:
        redis_url = None

    if not redis_url:
        return None

    try:
        import redis.asyncio as redis_async
        _redis_client = redis_async.from_url(redis_url, decode_responses=False)
        await _redis_client.ping()
        logger.info(f"[redis_cache] connected to {redis_url}")
        return _redis_client
    except Exception as exc:
        logger.warning(f"[redis_cache] connection failed: {exc}")
        _redis_client = None
        return None


def _local_get(key: str) -> Any | None:
    entry = _local_cache.get(key)
    if entry is None:
        return None
    value, expire_at = entry
    if expire_at < time.monotonic():
        _local_cache.pop(key, None)
        return None
    return value


def _local_set(key: str, value: Any, ttl: float) -> None:
    _local_cache[key] = (value, time.monotonic() + ttl)


def _tenant_prefix() -> str:
    """7.6.2 读取当前租户, 返回 key 前缀 tenant:{tid}: ; 无上下文返回空串 (后台任务/全局缓存保持兼容)."""
    try:
        from agentportcore.engine.server.middleware import current_tenant

        tenant = current_tenant.get()
    except Exception:
        return ""
    tid = getattr(tenant, "tenant_id", None)
    return f"tenant:{tid}:" if tid else ""


def _tenant_key(key: str) -> str:
    prefix = _tenant_prefix()
    if prefix and not key.startswith(prefix):
        return f"{prefix}{key}"
    return key


async def cache_get(key: str, ttl: float = 30.0) -> Any | None:
    key = _tenant_key(key)
    value = _local_get(key)
    if value is not None:
        return value

    r = await get_redis()
    if r is None:
        return None

    try:
        raw = await r.get(key)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except Exception:
            value = raw
        _local_set(key, value, ttl)
        return value
    except Exception as exc:
        logger.debug(f"[redis_cache] get {key} failed: {exc}")
        return None


async def cache_set(key: str, value: Any, ttl: int = 300) -> None:
    key = _tenant_key(key)
    _local_set(key, value, float(ttl))

    r = await get_redis()
    if r is None:
        return

    try:
        if isinstance(value, (dict, list)):
            raw = json.dumps(value, default=str)
        else:
            raw = str(value)
        await r.setex(key, ttl, raw)
    except Exception as exc:
        logger.debug(f"[redis_cache] set {key} failed: {exc}")


async def cache_delete(key: str) -> None:
    key = _tenant_key(key)
    _local_cache.pop(key, None)

    r = await get_redis()
    if r is None:
        return

    try:
        await r.delete(key)
    except Exception as exc:
        logger.debug(f"[redis_cache] delete {key} failed: {exc}")


async def cache_publish(channel: str, message: str) -> None:
    r = await get_redis()
    if r is None:
        return
    try:
        await r.publish(channel, message)
    except Exception as exc:
        logger.debug(f"[redis_cache] publish failed: {exc}")


async def checkpoint_blob_get(thread_id: str, checkpoint: str) -> bytes | None:
    r = await get_redis()
    if r is None:
        return None
    try:
        key = f"agentportcore:checkpoint:blob:{thread_id}:{checkpoint}"
        return await r.get(key)
    except Exception as exc:
        logger.debug(f"[redis_cache] checkpoint blob get failed: {exc}")
        return None


async def checkpoint_blob_set(thread_id: str, checkpoint: str, blob: bytes, ttl: int = 3600) -> None:
    r = await get_redis()
    if r is None:
        return
    try:
        key = f"agentportcore:checkpoint:blob:{thread_id}:{checkpoint}"
        await r.setex(key, ttl, blob)
    except Exception as exc:
        logger.debug(f"[redis_cache] checkpoint blob set failed: {exc}")


async def circuit_breaker_check(agent_slug: str) -> bool:
    r = await get_redis()
    if r is None:
        return True
    try:
        key = f"agentportcore:circuit_breaker:{agent_slug}"
        state = await r.get(key)
        if state == b"open":
            logger.warning(f"[circuit_breaker] {agent_slug} is OPEN")
            return False
        return True
    except Exception:
        return True


async def circuit_breaker_record_failure(agent_slug: str) -> None:
    r = await get_redis()
    if r is None:
        return
    try:
        counter = f"agentportcore:failure_count:{agent_slug}"
        failures = await r.incr(counter)
        await r.expire(counter, 60)
        if failures >= 5:
            key = f"agentportcore:circuit_breaker:{agent_slug}"
            await r.setex(key, 30, "open")
            logger.warning(f"[circuit_breaker] {agent_slug} tripped OPEN after {failures} failures")
    except Exception:
        pass


async def circuit_breaker_record_success(agent_slug: str) -> None:
    r = await get_redis()
    if r is None:
        return
    try:
        await r.delete(f"agentportcore:failure_count:{agent_slug}")
        key = f"agentportcore:circuit_breaker:{agent_slug}"
        await r.setex(key, 60, "closed")
    except Exception:
        pass


async def tenant_circuit_breaker_check(
    tenant_id: str,
    failure_rate_threshold: float = 0.5,
    consecutive_failure_threshold: int = 5,
) -> bool:
    """租户级熔断器检查 — 防止单个租户故障影响其他租户.

    Returns True 表示允许请求, False 表示租户已熔断.
    """
    if not tenant_id or tenant_id == "default":
        return True
    r = await get_redis()
    if r is None:
        return True
    try:
        state_key = f"agentportcore:tenant_cb:state:{tenant_id}"
        state = await r.get(state_key)
        if state == b"open":
            logger.warning(f"[tenant_cb] tenant={tenant_id} is OPEN")
            return False
        rate_key = f"agentportcore:tenant_cb:rate:{tenant_id}"
        raw = await r.get(rate_key)
        if raw:
            data = json.loads(raw)
            total = data.get("total", 0)
            failures = data.get("failures", 0)
            if total > 0 and (failures / total) >= failure_rate_threshold:
                return True
        return True
    except Exception:
        return True


async def tenant_circuit_breaker_record_failure(
    tenant_id: str,
    consecutive_failure_threshold: int = 5,
    open_state_duration_seconds: int = 60,
) -> None:
    """记录租户级失败, 连续失败超阈值时熔断."""
    if not tenant_id or tenant_id == "default":
        return
    r = await get_redis()
    if r is None:
        return
    try:
        counter_key = f"agentportcore:tenant_cb:consecutive:{tenant_id}"
        consecutive = await r.incr(counter_key)
        await r.expire(counter_key, 300)
        if consecutive >= consecutive_failure_threshold:
            state_key = f"agentportcore:tenant_cb:state:{tenant_id}"
            await r.setex(state_key, open_state_duration_seconds, "open")
            logger.warning(
                f"[tenant_cb] tenant={tenant_id} tripped OPEN "
                f"after {consecutive} consecutive failures"
            )
    except Exception:
        pass


async def tenant_circuit_breaker_record_success(tenant_id: str) -> None:
    """记录租户级成功, 重置连续失败计数."""
    if not tenant_id or tenant_id == "default":
        return
    r = await get_redis()
    if r is None:
        return
    try:
        await r.delete(f"agentportcore:tenant_cb:consecutive:{tenant_id}")
        state_key = f"agentportcore:tenant_cb:state:{tenant_id}"
        await r.setex(state_key, 60, "closed")
    except Exception:
        pass


async def setup_config_pubsub_invalidator(on_invalidate: Any = None) -> None:
    global _pubsub_task
    if _pubsub_task is not None:
        return

    r = await get_redis()
    if r is None:
        return

    async def _listen() -> None:
        try:
            pubsub = r.pubsub()
            await pubsub.subscribe("agentportcore:config:invalidate")
            async for message in pubsub.listen():
                if message["type"] == "message":
                    key_pattern = message["data"].decode() if isinstance(message["data"], bytes) else str(message["data"])
                    _local_cache.clear()
                    if on_invalidate is not None:
                        try:
                            await on_invalidate(key_pattern)
                        except Exception:
                            pass
                    logger.debug(f"[config_pubsub] invalidated local cache via pattern: {key_pattern}")
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug(f"[config_pubsub] listen stopped: {exc}")

    _pubsub_task = asyncio.create_task(_listen())
    logger.info("[redis_cache] config Pub/Sub listener started ✅")


def get_cache_info() -> dict[str, Any]:
    return {
        "redis_connected": _redis_client is not None,
        "local_cache_entries": len(_local_cache),
        "pubsub_listener": _pubsub_task is not None and not _pubsub_task.done(),
    }
