from __future__ import annotations

import uuid

from agentportcore.engine.domain.ports.acl import ACLPort, ResourceAccess
from agentportcore.engine.domain.value_objects.roles import (
    RESOURCE_ROLE_PERMISSIONS,
    is_at_least,
    system_action_allowed,
)
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    AppUser,
    KnowledgeBase,
    ResourcePermission,
)

RESOURCE_TYPES = frozenset({"kb", "project", "agent_instance", "system", "tenant"})
SUBJECT_TYPES = frozenset({"user", "department", "tenant"})


def _role_allows(role: str, action: str) -> bool:
    return action in RESOURCE_ROLE_PERMISSIONS.get(role or "viewer", frozenset())


class PostgresPermissionAdapter(ACLPort):
    """基于 resource_permissions 表的统一 ReBAC 适配器.

    替代旧的 KnowledgeBaseACL + SharePolicy 两套模型.
    支持 user/department/tenant 主体, 以及 project→kb 权限继承.
    """

    async def get_user_resource_access(
        self,
        uid: str,
        *,
        resource_type: str,
        tenant_id: str,
    ) -> list[ResourceAccess]:
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            direct_stmt = select(ResourcePermission.resource_id, ResourcePermission.role).where(
                ResourcePermission.resource_type == resource_type,
                ResourcePermission.subject_type == "user",
                ResourcePermission.subject_id == uid,
                ResourcePermission.tenant_id == tenant_id,
            )
            rows = (await db.execute(direct_stmt)).fetchall()
            return [ResourceAccess(resource_type=resource_type, resource_id=r[0], role=r[1] or "viewer") for r in rows]

    async def _resolve_user_roles(
        self,
        resource_type: str,
        resource_id: str,
        uid: str,
        *,
        tenant_id: str,
        department_id: str,
    ) -> set[str]:
        """解析用户对资源的所有角色 (含直接授权 / 部门 / 租户 / project 继承)."""
        from sqlalchemy import select

        if resource_type not in RESOURCE_TYPES:
            return set()

        subject_filters = [
            (ResourcePermission.subject_type == "user") & (ResourcePermission.subject_id == uid)
        ]
        if department_id:
            subject_filters.append(
                (ResourcePermission.subject_type == "department")
                & (ResourcePermission.subject_id == department_id)
            )
        if tenant_id:
            subject_filters.append(
                (ResourcePermission.subject_type == "tenant")
                & (ResourcePermission.subject_id == tenant_id)
            )

        from sqlalchemy import or_

        subject_clause = or_(*subject_filters)

        async with db_manager.read_session() as db:
            direct_stmt = select(ResourcePermission.role).where(
                ResourcePermission.resource_type == resource_type,
                ResourcePermission.resource_id == resource_id,
                ResourcePermission.tenant_id == tenant_id,
                subject_clause,
            )
            rows = (await db.execute(direct_stmt)).fetchall()
            roles = {r[0] or "viewer" for r in rows}

            if resource_type == "kb":
                project_id = await self._get_kb_project_id(db, resource_id)
                if project_id is not None:
                    inherit_stmt = select(ResourcePermission.role).where(
                        ResourcePermission.resource_type == "project",
                        ResourcePermission.resource_id == str(project_id),
                        ResourcePermission.tenant_id == tenant_id,
                        subject_clause,
                    )
                    inherit_rows = (await db.execute(inherit_stmt)).fetchall()
                    roles.update(r[0] or "viewer" for r in inherit_rows)

        return roles

    @staticmethod
    async def _get_kb_project_id(db, kb_id: str) -> int | None:
        from sqlalchemy import select

        stmt = select(KnowledgeBase.project_id).where(KnowledgeBase.id == kb_id)
        row = (await db.execute(stmt)).first()
        return row[0] if row and row[0] is not None else None

    async def check_system_action(self, uid: str, action: str) -> bool:
        """控制台系统级权限校验 — 基于 users.role 全局身份.

        action 取值见 SYSTEM_ACTION_ROLES (system:manage, user:manage 等).
        """
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            row = await db.execute(select(AppUser.role).where(AppUser.uid == uid))
            role = row.scalar_one_or_none()
        if not role:
            return False
        return system_action_allowed(action, role)

    async def authorize(
        self,
        resource_type: str,
        resource_id: str,
        uid: str,
        *,
        action: str = "read",
        tenant_id: str = "",
        department_id: str = "",
    ) -> bool:
        if resource_type == "system":
            return await self.check_system_action(uid, action)
        if resource_type == "tenant":
            return await self._authorize_tenant(uid, resource_id, action, tenant_id=tenant_id)

        roles = await self._resolve_user_roles(
            resource_type, resource_id, uid, tenant_id=tenant_id, department_id=department_id
        )
        if not roles:
            try:
                from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase

                if resource_type == "kb":
                    from sqlalchemy import select

                    async with db_manager.read_session() as db:
                        own_stmt = select(KnowledgeBase).where(
                            KnowledgeBase.id == resource_id,
                            KnowledgeBase.uid == uid,
                            ~KnowledgeBase.is_deleted,
                        )
                        if (await db.execute(own_stmt)).scalar_one_or_none() is not None:
                            return True
            except Exception:
                pass
            return False
        return any(_role_allows(role, action) for role in roles)

    async def _authorize_tenant(
        self, uid: str, target_tenant_id: str, action: str, *, tenant_id: str = ""
    ) -> bool:
        """租户级权限校验 — 系统角色可跨租户, 产品角色仅限本租户."""
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            row = await db.execute(
                select(AppUser.role, AppUser.tenant_id).where(AppUser.uid == uid)
            )
            user_role, user_tenant = row.first() or (None, None)
        if not user_role:
            return False

        if is_at_least(user_role, "support"):
            return system_action_allowed(action, user_role)

        if user_tenant != target_tenant_id:
            return False
        return system_action_allowed(action, user_role)

    async def filter_readable(
        self,
        resource_type: str,
        resource_ids: list[str],
        uid: str,
        *,
        tenant_id: str = "",
        department_id: str = "",
        action: str = "read",
    ) -> list[str]:
        if not resource_ids:
            return []

        from sqlalchemy import or_, select

        subject_filters = [
            (ResourcePermission.subject_type == "user") & (ResourcePermission.subject_id == uid)
        ]
        if department_id:
            subject_filters.append(
                (ResourcePermission.subject_type == "department")
                & (ResourcePermission.subject_id == department_id)
            )
        if tenant_id:
            subject_filters.append(
                (ResourcePermission.subject_type == "tenant")
                & (ResourcePermission.subject_id == tenant_id)
            )
        subject_clause = or_(*subject_filters)

        async with db_manager.read_session() as db:
            direct_stmt = select(ResourcePermission.resource_id, ResourcePermission.role).where(
                ResourcePermission.resource_type == resource_type,
                ResourcePermission.resource_id.in_(resource_ids),
                ResourcePermission.tenant_id == tenant_id,
                subject_clause,
            )
            rows = (await db.execute(direct_stmt)).fetchall()

            allowed: set[str] = set()
            for rid, role in rows:
                if _role_allows(role or "viewer", action):
                    allowed.add(rid)

            if resource_type == "kb":
                kb_project_stmt = select(KnowledgeBase.id, KnowledgeBase.project_id).where(
                    KnowledgeBase.id.in_(resource_ids)
                )
                kb_project_rows = (await db.execute(kb_project_stmt)).fetchall()
                project_to_kbs: dict[int, list[str]] = {}
                for kb_id, project_id in kb_project_rows:
                    if project_id is not None:
                        project_to_kbs.setdefault(int(project_id), []).append(kb_id)

                if project_to_kbs:
                    inherit_stmt = select(ResourcePermission.resource_id, ResourcePermission.role).where(
                        ResourcePermission.resource_type == "project",
                        ResourcePermission.resource_id.in_([str(p) for p in project_to_kbs]),
                        ResourcePermission.tenant_id == tenant_id,
                        subject_clause,
                    )
                    inherit_rows = (await db.execute(inherit_stmt)).fetchall()
                    for project_id_str, role in inherit_rows:
                        if _role_allows(role or "viewer", action):
                            for kb_id in project_to_kbs.get(int(project_id_str), []):
                                allowed.add(kb_id)

                try:
                    owner_stmt = select(KnowledgeBase.id).where(
                        KnowledgeBase.id.in_(resource_ids),
                        KnowledgeBase.uid == uid,
                        ~KnowledgeBase.is_deleted,
                    )
                    owner_rows = (await db.execute(owner_stmt)).scalars().all()
                    allowed.update(owner_rows)
                except Exception:
                    pass

        return [rid for rid in resource_ids if rid in allowed]

    async def grant(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
        role: str,
        *,
        tenant_id: str,
    ) -> None:
        from sqlalchemy import select

        async with db_manager.session() as db:
            existing = (
                await db.execute(
                    select(ResourcePermission).where(
                        ResourcePermission.resource_type == resource_type,
                        ResourcePermission.resource_id == resource_id,
                        ResourcePermission.subject_type == subject_type,
                        ResourcePermission.subject_id == subject_id,
                    )
                )
            ).scalar_one_or_none()

            if existing is None:
                db.add(
                    ResourcePermission(
                        id=uuid.uuid4().hex,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        subject_type=subject_type,
                        subject_id=subject_id,
                        role=role,
                        tenant_id=tenant_id,
                    )
                )
            else:
                existing.role = role
            await db.flush()

    async def revoke(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
    ) -> None:
        from sqlalchemy import delete

        async with db_manager.session() as db:
            await db.execute(
                delete(ResourcePermission).where(
                    ResourcePermission.resource_type == resource_type,
                    ResourcePermission.resource_id == resource_id,
                    ResourcePermission.subject_type == subject_type,
                    ResourcePermission.subject_id == subject_id,
                )
            )
            await db.flush()

    async def list_permissions(
        self,
        resource_type: str,
        resource_id: str,
    ) -> list[dict]:
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            stmt = select(ResourcePermission).where(
                ResourcePermission.resource_type == resource_type,
                ResourcePermission.resource_id == resource_id,
            )
            rows = (await db.execute(stmt)).scalars().all()
            return [
                {
                    "resource_type": r.resource_type,
                    "resource_id": r.resource_id,
                    "subject_type": r.subject_type,
                    "subject_id": r.subject_id,
                    "role": r.role,
                    "tenant_id": r.tenant_id,
                    "created_at": r.created_at,
                }
                for r in rows
            ]


_permission_adapter: PostgresPermissionAdapter | None = None


def get_permission_adapter() -> PostgresPermissionAdapter:
    global _permission_adapter
    if _permission_adapter is None:
        try:
            from agentportcore.engine.application import deps as _deps

            if getattr(_deps, "_initialized", False):
                inst = getattr(_deps, "knowledge_acl", None)
                if isinstance(inst, PostgresPermissionAdapter):
                    _permission_adapter = inst
        except Exception:
            pass
        if _permission_adapter is None:
            _permission_adapter = PostgresPermissionAdapter()
    return _permission_adapter


def get_acl_adapter() -> PostgresPermissionAdapter:
    """向后兼容入口 — 委托给统一权限适配器."""
    return get_permission_adapter()