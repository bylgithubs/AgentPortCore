from __future__ import annotations

from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.authz.schema import build_relationship
from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient
from loguru import logger


async def _batch_write(client: SpiceDBClient, rels: list[dict[str, Any]], batch_size: int = 500) -> int:
    written = 0
    for i in range(0, len(rels), batch_size):
        chunk = rels[i : i + batch_size]
        await client.write_relationships(writes=chunk)
        written += len(chunk)
    return written


async def full_sync_to_spicedb() -> dict[str, int]:
    """全量同步 PG → SpiceDB (7.3.10 / 任务 5).

    同步内容:
      1. users(tenant_id, role) → tenant#owner/member/viewer@user
      2. resource_permissions → <resource>#role@subject
      3. groups(parent_id) → group#parent@group
      4. group_members(uid, group_id) → group#member@user
         (group_members 由 SCIM 同步写入, 是 group 授权链路的数据源;
          有此边后 group#inherited_member 递归在 SpiceDB 侧直接生效)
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
    }
    try:
        rels: list[dict[str, Any]] = []
        async with db_manager.read_session() as db:
            users = await db.execute(
                select(AppUser.uid, AppUser.tenant_id, AppUser.role).where(AppUser.is_active.is_(True))
            )
            for uid, tenant_id, role in users.all():
                if not tenant_id:
                    continue
                relation = "owner" if role == "owner" else ("viewer" if role == "viewer" else "member")
                rels.append(build_relationship("tenant", tenant_id, relation, "user", uid))
            stats["tenant_memberships"] = await _batch_write(client, rels)

            rels = []
            perms = await db.execute(
                select(
                    ResourcePermission.resource_type,
                    ResourcePermission.resource_id,
                    ResourcePermission.role,
                    ResourcePermission.subject_type,
                    ResourcePermission.subject_id,
                )
            )
            for rt, rid, role, st, sid in perms.all():
                rels.append(build_relationship(rt, rid, role, st, sid))
            stats["resource_grants"] = await _batch_write(client, rels)

            rels = []
            groups = await db.execute(
                select(Group.id, Group.parent_id).where(Group.parent_id.is_not(None))
            )
            for group_id, parent_id in groups.all():
                rels.append(
                    build_relationship("group", group_id, "parent", "group", parent_id, subject_relation="")
                )
            stats["group_parent_edges"] = await _batch_write(client, rels)

            rels = []
            members = await db.execute(
                select(GroupMember.group_id, GroupMember.uid)
            )
            for group_id, uid in members.all():
                rels.append(build_relationship("group", group_id, "member", "user", uid))
            stats["group_members"] = await _batch_write(client, rels)
    finally:
        await client.aclose()

    logger.info(f"[authz] full sync complete: {stats}")
    return stats