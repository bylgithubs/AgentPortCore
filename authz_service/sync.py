from __future__ import annotations

from typing import Any

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient
from loguru import logger


def _rel(rt: str, rid: str, relation: str, st: str, sid: str) -> dict[str, Any]:
    return {
        "relationship": {
            "resource": {"objectType": rt, "objectId": str(rid)},
            "relation": relation,
            "subject": {"object": {"objectType": st, "objectId": str(sid)}},
        }
    }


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
      3. departments(parent_id) → department#parent@department
         (department#member@user 因 AppUser 无 department_id 字段暂不同步,
          部门授权仍由 PG 适配器祖先链兜底; 待 users.department_id 迁移后补齐)
    """
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import (
        AppUser,
        Department,
        ResourcePermission,
    )
    from sqlalchemy import select

    s = get_settings()
    client = SpiceDBClient(
        s.spicedb_http_url, token=s.spicedb_token, timeout=s.authz_service_timeout_seconds
    )
    stats = {"tenant_memberships": 0, "resource_grants": 0, "department_edges": 0}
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
                rels.append(_rel("tenant", tenant_id, relation, "user", uid))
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
                rels.append(_rel(rt, rid, role, st, sid))
            stats["resource_grants"] = await _batch_write(client, rels)

            rels = []
            depts = await db.execute(
                select(Department.id, Department.parent_id).where(Department.parent_id.is_not(None))
            )
            for dept_id, parent_id in depts.all():
                rels.append(_rel("department", dept_id, "parent", "department", parent_id))
            stats["department_edges"] = await _batch_write(client, rels)
    finally:
        await client.aclose()

    logger.info(f"[authz] full sync complete: {stats}")
    return stats
