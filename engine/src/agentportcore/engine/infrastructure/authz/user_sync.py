from __future__ import annotations

import uuid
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


async def sync_user_group_membership(
    uid: str, tenant_id: str | None, group_external_ids: list[str] | None
) -> None:
    """SSO/SCIM groups claim → 落库 groups / group_members (PG 事实源).

    是 group 授权链路的数据源入口: 用户属于哪些组由 group_members 决定, 鉴权入口
    (knowledge_auth / list_kbs) 再经 PostgresPermissionAdapter.resolve_user_group_ids
    读取并展开祖先链完成递归授权. 若 IdP 不下发 groups claim 则静默跳过 (不破坏
    已存在的 SCIM 同步数据); 组移除由 SCIM DELETE 流程处理, 此处只做增量幂等写入.
    失败仅告警不影响登录主流程.
    """
    if not uid or not tenant_id:
        return
    identifiers = [g for g in (group_external_ids or []) if isinstance(g, str) and g]
    if not identifiers:
        return
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import Group, GroupMember
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert

    try:
        async with db_manager.session(uid=uid) as db:
            for ext in identifiers:
                row = (
                    await db.execute(
                        select(Group.id).where(
                            Group.tenant_id == tenant_id,
                            Group.external_id == ext,
                            ~Group.is_deleted,
                        )
                    )
                ).first()
                if row:
                    group_id = row[0]
                else:
                    group_id = uuid.uuid4().hex
                    db.add(
                        Group(
                            id=group_id,
                            tenant_id=tenant_id,
                            name=ext[:256],
                            external_id=ext,
                            is_deleted=False,
                        )
                    )
                await db.execute(
                    insert(GroupMember)
                    .values(
                        id=uuid.uuid4().hex,
                        group_id=group_id,
                        uid=uid,
                        tenant_id=tenant_id,
                    )
                    .on_conflict_do_nothing(index_elements=["group_id", "uid"])
                )
        logger.debug(
            f"[authz] synced user group membership: user:{uid} -> {len(identifiers)} groups"
        )
    except Exception as exc:
        logger.warning(f"[authz] sync user group membership failed (user:{uid}): {exc}")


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
