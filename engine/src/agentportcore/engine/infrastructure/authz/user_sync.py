from __future__ import annotations

from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.roles import is_system_role
from agentportcore.engine.infrastructure.authz.schema import build_relationship
from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient
from loguru import logger

_TENANT_RELATIONS = ("owner", "member", "viewer")


def _role_to_relation(role: str | None) -> str:
    if role == "owner":
        return "owner"
    if role == "viewer":
        return "viewer"
    return "member"


def sync_enabled() -> bool:
    """仅当装配 authz_service 或开启影子双写时同步 SpiceDB (7.3.10)."""
    s = get_settings()
    return s.permission_adapter_impl == "authz_service" or s.authz_service_shadow_enabled


async def _invalidate_sdk_cache() -> None:
    """授权关系变更后失效 SDK 本地缓存, 并广播跨实例失效 (7.17.4)."""
    try:
        from agentportcore.engine.infrastructure.postgres.permission_adapter import (
            get_permission_adapter,
        )

        adapter = get_permission_adapter()
        cache = getattr(adapter, "cache", None)
        if cache is not None and hasattr(cache, "clear"):
            cache.clear()
    except Exception:
        pass
    try:
        from .cache_invalidation import publish_authz_cache_invalidation

        await publish_authz_cache_invalidation()
    except Exception:
        pass


def _new_client() -> SpiceDBClient:
    s = get_settings()
    return SpiceDBClient(
        s.spicedb_http_url,
        token=s.spicedb_token,
        timeout=s.authz_service_timeout_seconds,
    )


async def sync_user_tenant_membership(uid: str, tenant_id: str | None, role: str | None) -> None:
    """用户创建/角色变更 → 写 tenant#{relation}@user#{uid} 到 SpiceDB (7.3.10).

    幂等: 先删除该用户在该租户的其它关系, 再写入目标关系, 兼容角色变更.
    失败仅告警不影响主流程 (PG 为迁移期事实源).
    """
    if not sync_enabled() or not uid or not tenant_id:
        return
    # 7.3.10: 系统级角色 (super_admin/ops/support) 不进 SpiceDB, 仍由 RBAC 入口层
    # (check_system_action) / authz-service 查 users.role 判定, 职责不重叠.
    if is_system_role(role or ""):
        return
    client = _new_client()
    try:
        relation = _role_to_relation(role)
        deletes = [
            build_relationship("tenant", tenant_id, r, "user", uid)
            for r in _TENANT_RELATIONS if r != relation
        ]
        await client.write_relationships(
            writes=[build_relationship("tenant", tenant_id, relation, "user", uid)], deletes=deletes
        )
        await _invalidate_sdk_cache()
        logger.debug(
            f"[authz] synced user tenant membership: user:{uid} -> tenant:{tenant_id}#{relation}"
        )
    except Exception as exc:
        logger.warning(f"[authz] sync user tenant membership failed (user:{uid}): {exc}")
    finally:
        await client.aclose()


async def purge_user_relationships(uid: str) -> None:
    """用户禁用/删除 → 清理 SpiceDB 中该用户的全部关系 tuple (7.3.10).

    遍历所有资源类型读取 subject 为该 user 的全部关系 (含各资源 owner/member/viewer
    及 tenant 归属) 并删除, 避免残留授权; 失败仅告警 (PG 为迁移期事实源).
    """
    if not sync_enabled() or not uid:
        return
    from .schema import SPICEDB_RESOURCE_TYPES

    client = _new_client()
    try:
        deletes: list[dict[str, Any]] = []
        for rtype in SPICEDB_RESOURCE_TYPES:
            try:
                rels = await client.read_relationships(
                    rtype, subject_type="user", subject_id=uid, fully_consistent=True
                )
            except Exception as exc:
                logger.warning(
                    f"[authz] purge read failed (user:{uid}, type:{rtype}): {exc}"
                )
                continue
            for rel in rels:
                deletes.append({"relationship": rel})
        if deletes:
            await client.write_relationships(deletes=deletes)
        await _invalidate_sdk_cache()
        logger.debug(
            f"[authz] purged all relationships for user:{uid} ({len(deletes)} tuples)"
        )
    except Exception as exc:
        logger.warning(f"[authz] purge user relationships failed (user:{uid}): {exc}")
    finally:
        await client.aclose()