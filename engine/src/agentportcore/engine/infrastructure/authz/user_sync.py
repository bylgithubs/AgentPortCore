from __future__ import annotations

from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.value_objects.roles import is_system_role
from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient
from loguru import logger

_TENANT_RELATIONS = ("owner", "member", "viewer")


def _role_to_relation(role: str | None) -> str:
    if role == "owner":
        return "owner"
    if role == "viewer":
        return "viewer"
    return "member"


def _tenant_user_rel(tenant_id: str, relation: str, uid: str) -> dict[str, Any]:
    return {
        "relationship": {
            "resource": {"objectType": "tenant", "objectId": str(tenant_id)},
            "relation": relation,
            "subject": {"object": {"objectType": "user", "objectId": str(uid)}},
        }
    }


def sync_enabled() -> bool:
    """仅当装配 authz_service 或开启影子双写时同步 SpiceDB (7.3.10)."""
    s = get_settings()
    return s.permission_adapter_impl == "authz_service" or s.authz_service_shadow_enabled


def _invalidate_sdk_cache() -> None:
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
        deletes = [_tenant_user_rel(tenant_id, r, uid) for r in _TENANT_RELATIONS if r != relation]
        await client.write_relationships(writes=[_tenant_user_rel(tenant_id, relation, uid)], deletes=deletes)
        _invalidate_sdk_cache()
        logger.debug(
            f"[authz] synced user tenant membership: user:{uid} -> tenant:{tenant_id}#{relation}"
        )
    except Exception as exc:
        logger.warning(f"[authz] sync user tenant membership failed (user:{uid}): {exc}")
    finally:
        await client.aclose()


async def remove_user_tenant_membership(uid: str, tenant_id: str | None = None) -> None:
    """用户禁用/删除 → 清理 tenant 归属 tuple (7.3.10).

    指定 tenant_id 时删除该用户在该租户的全部关系; 未指定时清理 SDK 缓存即可.
    """
    if not sync_enabled() or not uid:
        return
    client = _new_client()
    try:
        if tenant_id:
            deletes = [_tenant_user_rel(tenant_id, r, uid) for r in _TENANT_RELATIONS]
            await client.write_relationships(deletes=deletes)
        _invalidate_sdk_cache()
        logger.debug(f"[authz] removed user tenant membership: user:{uid}")
    except Exception as exc:
        logger.warning(f"[authz] remove user tenant membership failed (user:{uid}): {exc}")
    finally:
        await client.aclose()
