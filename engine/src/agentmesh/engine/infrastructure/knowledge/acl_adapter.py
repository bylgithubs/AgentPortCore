from __future__ import annotations

import uuid
from typing import Any

from loguru import logger

from agentmesh.engine.domain.ports.acl import ACLPort, KBAccess, PermissionDenied
from agentmesh.engine.infrastructure.postgres.database import db_manager
from agentmesh.engine.infrastructure.postgres.models import KnowledgeBaseACL


class PostgresACLAdapter(ACLPort):
    async def get_user_kb_access(
        self, uid: str, tenant_id: str | None = None
    ) -> list[KBAccess]:
        from sqlalchemy import select, union

        async with db_manager.read_session() as db:
            owner_stmt = select(KnowledgeBaseACL.kb_id, KnowledgeBaseACL.role).where(
                KnowledgeBaseACL.grantee_uid == uid,
            )
            result = await db.execute(owner_stmt)
            rows = result.fetchall()

            owner_kb_stmt = select(
                KnowledgeBaseACL.kb_id,
                KnowledgeBaseACL.role,
            ).where(
                KnowledgeBaseACL.grantee_uid == uid,
            )
            kb_rows = (await db.execute(owner_kb_stmt)).fetchall()

            access_list: list[KBAccess] = []
            for row in kb_rows:
                access_list.append(KBAccess(kb_id=row[0], role=row[1] or "viewer"))

            return access_list

    async def authorize_kb(
        self, kb_id: str, uid: str, action: str = "read"
    ) -> bool:
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            stmt = select(KnowledgeBaseACL).where(
                KnowledgeBaseACL.kb_id == kb_id,
                KnowledgeBaseACL.grantee_uid == uid,
            )
            result = await db.execute(stmt)
            row = result.scalar_one_or_none()

            if row is None:
                try:
                    from agentmesh.engine.infrastructure.postgres.models import KnowledgeBase
                    kb_stmt = select(KnowledgeBase).where(KnowledgeBase.id == kb_id, KnowledgeBase.uid == uid)
                    own_result = await db.execute(kb_stmt)
                    if own_result.scalar_one_or_none() is not None:
                        return True
                except Exception:
                    pass
                return False

            role = row.role or "viewer"
            permissions: dict[str, set[str]] = {
                "owner": {"read", "write", "delete", "share"},
                "editor": {"read", "write"},
                "viewer": {"read"},
            }
            allowed = permissions.get(role, set())
            return action in allowed

    async def filter_readable_kbs(
        self, kb_ids: list[str], uid: str, *, capability: str = "read"
    ) -> list[str]:
        if not kb_ids:
            return []

        from sqlalchemy import select

        permissions: dict[str, set[str]] = {
            "owner": {"read", "write", "delete", "share"},
            "editor": {"read", "write"},
            "viewer": {"read"},
        }

        async with db_manager.read_session() as db:
            acl_stmt = select(
                KnowledgeBaseACL.kb_id, KnowledgeBaseACL.role
            ).where(
                KnowledgeBaseACL.kb_id.in_(kb_ids),
                KnowledgeBaseACL.grantee_uid == uid,
            )
            acl_result = await db.execute(acl_stmt)
            acl_rows = acl_result.fetchall()

            allowed_via_acl: set[str] = set()
            for acl_kb_id, role in acl_rows:
                perms = permissions.get(role or "viewer", set())
                if capability in perms:
                    allowed_via_acl.add(acl_kb_id)

            try:
                from agentmesh.engine.infrastructure.postgres.models import KnowledgeBase
                owner_stmt = select(KnowledgeBase.id).where(
                    KnowledgeBase.id.in_(kb_ids),
                    KnowledgeBase.uid == uid,
                    KnowledgeBase.is_deleted == False,
                )
                owner_result = await db.execute(owner_stmt)
                owner_rows = owner_result.scalars().all()
            except Exception:
                owner_rows = []

            allowed = allowed_via_acl | set(owner_rows)
            return [kb_id for kb_id in kb_ids if kb_id in allowed]


def ensure_owner_acl_record(kb_id: str, owner_uid: str) -> None:
    pass


async def grant_kb_permission(
    kb_id: str,
    owner_uid: str,
    grantee_uid: str,
    role: str = "viewer",
) -> None:
    async with db_manager.session() as db:
        existing = (
            await db.execute(
                select(KnowledgeBaseACL).where(
                    KnowledgeBaseACL.kb_id == kb_id,
                    KnowledgeBaseACL.grantee_uid == grantee_uid,
                )
            )
        ).scalar_one_or_none()

        if existing is None:
            db.add(
                KnowledgeBaseACL(
                    id=uuid.uuid4().hex,
                    kb_id=kb_id,
                    owner_uid=owner_uid,
                    grantee_uid=grantee_uid,
                    role=role,
                )
            )
        else:
            existing.role = role
        await db.flush()


async def revoke_kb_permission(
    kb_id: str, grantee_uid: str
) -> None:
    from sqlalchemy import delete

    async with db_manager.session() as db:
        await db.execute(
            delete(KnowledgeBaseACL).where(
                KnowledgeBaseACL.kb_id == kb_id,
                KnowledgeBaseACL.grantee_uid == grantee_uid,
            )
        )
        await db.flush()


_acl_adapter: ACLPort | None = None


def get_acl_adapter() -> ACLPort:
    global _acl_adapter
    if _acl_adapter is None:
        try:
            from agentmesh.engine.application import deps as _deps

            if getattr(_deps, "_initialized", False):
                inst = getattr(_deps, "knowledge_acl", None)
                if inst is not None:
                    _acl_adapter = inst
        except Exception:
            pass
        if _acl_adapter is None:
            _acl_adapter = PostgresACLAdapter()
    return _acl_adapter