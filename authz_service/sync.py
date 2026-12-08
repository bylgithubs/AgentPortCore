from __future__ import annotations

from typing import Any, Callable

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.authz.schema import (
    SPICEDB_RESOURCE_TYPES,
    build_relationship,
)
from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient
from loguru import logger

_AUTH_ROLES = ("owner", "member", "viewer")
_AUTH_SUBJECTS = ("user", "group", "tenant")
_RESOURCE_AUTH_TYPES = tuple(t for t in SPICEDB_RESOURCE_TYPES if t not in ("tenant", "group"))


def _role_to_relation(role: str | None) -> str:
    return "owner" if role == "owner" else ("viewer" if role == "viewer" else "member")


def _extract_rel_key(rel: dict[str, Any]) -> tuple[str, str, str, str, str]:
    res = rel.get("resource", {})
    subj = (rel.get("subject") or {}).get("object", {}) or {}
    return (
        res.get("objectType", ""),
        res.get("objectId", ""),
        rel.get("relation", ""),
        subj.get("objectType", ""),
        subj.get("objectId", ""),
    )


def _key_resource(raw: tuple) -> tuple | None:
    rt, _rid, relation, st, _sid = raw
    if rt in _RESOURCE_AUTH_TYPES and relation in _AUTH_ROLES and st in _AUTH_SUBJECTS:
        return raw
    return None


def _key_tenant(raw: tuple) -> tuple | None:
    rt, rid, relation, st, sid = raw
    if rt == "tenant" and relation in _AUTH_ROLES and st == "user":
        return (rid, relation, sid)
    return None


def _key_group_parent(raw: tuple) -> tuple | None:
    rt, rid, relation, st, sid = raw
    if rt == "group" and relation == "parent" and st == "group":
        return (rid, sid)
    return None


def _key_group_member(raw: tuple) -> tuple | None:
    rt, rid, relation, st, sid = raw
    if rt == "group" and relation == "member" and st == "user":
        return (rid, sid)
    return None


async def _batch_write(
    client: SpiceDBClient, rels: list[dict[str, Any]], batch_size: int = 500
) -> int:
    written = 0
    for i in range(0, len(rels), batch_size):
        chunk = rels[i : i + batch_size]
        await client.write_relationships(writes=chunk)
        written += len(chunk)
    return written


async def _batch_delete(
    client: SpiceDBClient, rels: list[dict[str, Any]], batch_size: int = 500
) -> int:
    deleted = 0
    for i in range(0, len(rels), batch_size):
        chunk = [{"relationship": r} for r in rels[i : i + batch_size]]
        await client.write_relationships(deletes=chunk)
        deleted += len(chunk)
    return deleted


async def _reconcile(
    client: SpiceDBClient,
    resource_types: list[str],
    pg_keys: set[tuple],
    key_fn: Callable[[tuple], tuple | None],
) -> int:
    """收敛: 读取 SpiceDB 指定类型关系, 删除 pg_keys 中不存在的孤儿.

    仅删除 key_fn 命中范围内的关系 (如 owner/member/viewer 授权边), 不触碰
    resource→tenant / resource→project / resource→agent 等结构边, 避免误删.
    """
    spicedb: dict[tuple, dict[str, Any]] = {}
    for rt in resource_types:
        for rel in await client.read_relationships(rt, fully_consistent=True):
            k = key_fn(_extract_rel_key(rel))
            if k is not None:
                spicedb[k] = rel
    orphans = [rel for k, rel in spicedb.items() if k not in pg_keys]
    if orphans:
        await _batch_delete(client, orphans)
    return len(orphans)


async def _safe_reconcile(
    name: str,
    client: SpiceDBClient,
    resource_types: list[str],
    pg_keys: set[tuple],
    key_fn: Callable[[tuple], tuple | None],
) -> int:
    try:
        return await _reconcile(client, resource_types, pg_keys, key_fn)
    except Exception as exc:
        logger.warning(f"[authz] reconcile {name} failed (orphans may persist): {exc}")
        return 0


async def full_sync_to_spicedb() -> dict[str, int]:
    """全量同步 PG → SpiceDB (7.3.10 / 任务 5).

    同步内容:
      1. users(tenant_id, role) → tenant#owner/member/viewer@user
      2. resource_permissions → <resource>#role@subject
      3. groups(parent_id) → group#parent@group
      4. group_members(uid, group_id) → group#member@user
         (group_members 由 SCIM 同步写入, 是 group 授权链路的数据源;
          有此边后 group#inherited_member 递归在 SpiceDB 侧直接生效)

    每类写入后执行收敛: 删除 SpiceDB 中存在但 PG 已无对应行的孤儿关系,
    修复 revoke 失败 / 历史残留导致的 authz-shadow MISMATCH (authz=True pg=False).
    """
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import (
        AppUser,
        Group,
        GroupMember,
        ResourcePermission,
    )
    from sqlalchemy import select

    s = get_settings()
    client = SpiceDBClient(
        s.spicedb_http_url, token=s.spicedb_token, timeout=s.authz_service_timeout_seconds
    )
    stats = {
        "tenant_memberships": 0,
        "resource_grants": 0,
        "group_parent_edges": 0,
        "group_members": 0,
        "deleted_orphans": 0,
    }
    try:
        async with db_manager.read_session() as db:
            users = await db.execute(
                select(AppUser.uid, AppUser.tenant_id, AppUser.role).where(AppUser.is_active.is_(True))
            )
            tenant_rels: list[dict[str, Any]] = []
            pg_tenant: set[tuple] = set()
            for uid, tenant_id, role in users.all():
                if not tenant_id:
                    continue
                relation = _role_to_relation(role)
                tenant_rels.append(build_relationship("tenant", tenant_id, relation, "user", uid))
                pg_tenant.add((tenant_id, relation, uid))
            stats["tenant_memberships"] = await _batch_write(client, tenant_rels)
            stats["deleted_orphans"] += await _safe_reconcile(
                "tenant_memberships", client, ["tenant"], pg_tenant, _key_tenant
            )

            perms = await db.execute(
                select(
                    ResourcePermission.resource_type,
                    ResourcePermission.resource_id,
                    ResourcePermission.role,
                    ResourcePermission.subject_type,
                    ResourcePermission.subject_id,
                )
            )
            res_rels: list[dict[str, Any]] = []
            pg_res: set[tuple] = set()
            for rt, rid, role, st, sid in perms.all():
                res_rels.append(build_relationship(rt, rid, role, st, sid))
                pg_res.add((rt, rid, role, st, sid))
            stats["resource_grants"] = await _batch_write(client, res_rels)
            stats["deleted_orphans"] += await _safe_reconcile(
                "resource_grants", client, list(_RESOURCE_AUTH_TYPES), pg_res, _key_resource
            )

            groups = await db.execute(
                select(Group.id, Group.parent_id).where(Group.parent_id.is_not(None))
            )
            gp_rels: list[dict[str, Any]] = []
            pg_gp: set[tuple] = set()
            for group_id, parent_id in groups.all():
                gp_rels.append(
                    build_relationship("group", group_id, "parent", "group", parent_id, subject_relation="")
                )
                pg_gp.add((group_id, parent_id))
            stats["group_parent_edges"] = await _batch_write(client, gp_rels)
            stats["deleted_orphans"] += await _safe_reconcile(
                "group_parent_edges", client, ["group"], pg_gp, _key_group_parent
            )

            members = await db.execute(select(GroupMember.group_id, GroupMember.uid))
            gm_rels: list[dict[str, Any]] = []
            pg_gm: set[tuple] = set()
            for group_id, uid in members.all():
                gm_rels.append(build_relationship("group", group_id, "member", "user", uid))
                pg_gm.add((group_id, uid))
            stats["group_members"] = await _batch_write(client, gm_rels)
            stats["deleted_orphans"] += await _safe_reconcile(
                "group_members", client, ["group"], pg_gm, _key_group_member
            )
    finally:
        await client.aclose()

    logger.info(f"[authz] full sync complete: {stats}")
    return stats