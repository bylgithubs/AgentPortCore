from __future__ import annotations

import time
from typing import Any

from loguru import logger

# Redis 黑名单: 单个 jti 显式吊销 (TTL = 剩余有效期, 不永久膨胀, 7.8.9)
_KEY_BLACKLIST = "authz:token:blacklist:{jti}"
# 按 uid 的吊销时间戳: 权限变更后, iat < 该值的 token 一律失效 (闭合最长 60min 残留窗口)
_KEY_REVOKED_BEFORE = "authz:token:revoked_before:{uid}"


def _enabled() -> bool:
    try:
        from agentportcore.engine.config.settings import get_settings

        return get_settings().authz_token_revocation_enabled
    except Exception:
        return True


def _refresh_ttl_seconds() -> int:
    try:
        from agentportcore.engine.config.settings import get_settings

        return max(1, get_settings().jwt_refresh_expire_days) * 86400
    except Exception:
        return 7 * 86400


async def _redis() -> Any | None:
    if not _enabled():
        return None
    try:
        from agentportcore.engine.infrastructure.cache.redis_cache import get_redis

        return await get_redis()
    except Exception:
        return None


def _to_float(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    try:
        return float(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw)
    except (TypeError, ValueError):
        return None


async def revoke_user_tokens(uid: str, *, ttl_seconds: int | None = None) -> None:
    """权限变更 (角色降级/禁用/删除/移出租户) 后吊销该 uid 全部已签发 token (7.8.9).

    写入 revoked_before 时间戳: 所有 iat 早于此刻的 access/refresh token 立即失效.
    TTL 取 refresh token 有效期, 到期后自动清理, 不永久膨胀.
    Redis 不可用时仅记录 debug, 不阻塞主流程 (残留风险受 token TTL 约束).
    """
    if not uid:
        return
    r = await _redis()
    if r is None:
        logger.debug(f"[authz] revoke_user_tokens skipped (redis unavailable): uid={uid}")
        return
    ttl = ttl_seconds or _refresh_ttl_seconds()
    try:
        await r.setex(_KEY_REVOKED_BEFORE.format(uid=uid), ttl, str(time.time()))
        logger.info(f"[authz] revoked tokens issued before now for uid={uid}")
    except Exception as exc:
        logger.debug(f"[authz] revoke_user_tokens failed (uid={uid}): {exc}")


async def blacklist_jti(jti: str, *, ttl_seconds: int) -> None:
    """显式吊销单个 jti (如登出/主动失效), TTL = 剩余有效期 (7.8.9)."""
    if not jti or ttl_seconds <= 0:
        return
    r = await _redis()
    if r is None:
        return
    try:
        await r.setex(_KEY_BLACKLIST.format(jti=jti), ttl_seconds, "1")
    except Exception as exc:
        logger.debug(f"[authz] blacklist_jti failed (jti={jti}): {exc}")


async def is_token_revoked(payload: dict[str, Any] | None) -> bool:
    """判定已解码 token 是否被吊销.

    命中任一即吊销: jti 在黑名单 / iat 早于 uid 的 revoked_before.
    Redis 不可用 → 返回 False (放行), 残留风险受 token TTL 约束, 避免 Redis 故障锁死全站.
    """
    if not payload:
        return False
    r = await _redis()
    if r is None:
        return False
    uid = payload.get("sub")
    jti = payload.get("jti")
    try:
        if jti:
            if await r.exists(_KEY_BLACKLIST.format(jti=jti)):
                return True
        if uid:
            raw = await r.get(_KEY_REVOKED_BEFORE.format(uid=uid))
            revoked_at = _to_float(raw)
            if revoked_at is not None:
                iat = payload.get("iat")
                if isinstance(iat, (int, float)) and float(iat) < revoked_at:
                    return True
    except Exception as exc:
        logger.debug(f"[authz] is_token_revoked check failed: {exc}")
        return False
    return False
