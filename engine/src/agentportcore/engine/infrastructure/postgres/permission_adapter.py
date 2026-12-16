from __future__ import annotations

import uuid
from typing import Any

from agentportcore.engine.domain.ports.acl import ACLPort, ResourceAccess
from agentportcore.engine.domain.value_objects.roles import (
    is_at_least,
    system_action_allowed,
)
from agentportcore.engine.infrastructure.authz.audit import (
    record_authz_deny,
    record_authz_grant,
    record_authz_revoke,
)
from agentportcore.engine.infrastructure.authz.schema import RESOURCE_TYPES, role_permissions
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    AppUser,
    Group,
    GroupMember,
    KnowledgeBase,
    ResourcePermission,
)

SUBJECT_TYPES = frozenset({"user", "group", "tenant"})


def _role_allows(resource_type: str, role: str, action: str) -> bool:
    return action in role_permissions(resource_type, role)


class PostgresPermissionAdapter(ACLPort):
    """基于 resource_permissions 表的统一 ReBAC 适配器.

    替代旧的 KnowledgeBaseACL + SharePolicy 两套模型.
    支持 user/group/tenant 主体, 以及 project→kb 权限继承.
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

    @staticmethod
    async def resolve_user_group_ids(uid: str, tenant_id: str) -> list[str]:
        """查询用户直属的组 ID 列表 (数据源自 group_members, 由 SCIM 同步写入).

        供鉴权入口 (knowledge_auth 等) 调用, 将结果作为 group_ids 传入 authorize/filter_readable.
        嵌套祖先组由 _resolve_group_ancestor_ids 在适配器内部展开, 此处只返回直属组.
        """
        from sqlalchemy import select

        if not uid:
            return []
        async with db_manager.read_session() as db:
            rows = await db.execute(
                select(GroupMember.group_id).where(
                    GroupMember.uid == uid, GroupMember.tenant_id == tenant_id
                )
            )
            return [r[0] for r in rows.fetchall() if r[0]]

    async def _resolve_user_roles(
        self,
        resource_type: str,
        resource_id: str,
        uid: str,
        *,
        tenant_id: str,
        group_ids: list[str] | None = None,
    ) -> set[str]:
        """解析用户对资源的所有角色 (含直接授权 / 组 / 租户 / project 继承)."""
        from sqlalchemy import select

        if resource_type not in RESOURCE_TYPES:
            return set()

        from sqlalchemy import or_

        async with db_manager.read_session() as db:
            subject_filters = [
                (ResourcePermission.subject_type == "user") & (ResourcePermission.subject_id == uid)
            ]
            ancestor_group_ids: list[str] = []
            for gid in (group_ids or []):
                ancestor_group_ids.extend(await self._resolve_group_ancestor_ids(db, gid, tenant_id))
            if ancestor_group_ids:
                subject_filters.append(
                    (ResourcePermission.subject_type == "group")
                    & (ResourcePermission.subject_id.in_(list(dict.fromkeys(ancestor_group_ids))))
                )
            if tenant_id:
                subject_filters.append(
                    (ResourcePermission.subject_type == "tenant")
                    & (ResourcePermission.subject_id == tenant_id)
                )
            subject_clause = or_(*subject_filters)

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

    @staticmethod
    async def _resolve_group_ancestor_ids(db, group_id: str, tenant_id: str) -> list[str]:
        """解析组及其祖先链 (含自身), 用于组授权递归匹配.

        替代非递归的精确匹配: 授予父组权限时, 子组成员应继承可见.
        带环检测避免脏数据导致死循环.
        """
        from sqlalchemy import select

        ids: list[str] = []
        seen: set[str] = set()
        current: str | None = group_id
        while current and current not in seen:
            seen.add(current)
            ids.append(current)
            row = await db.execute(
                select(Group.parent_id).where(
                    Group.id == current,
                    Group.tenant_id == tenant_id,
                    ~Group.is_deleted,
                )
            )
            current = row.scalar_one_or_none()
        return ids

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
        group_ids: list[str] | None = None,
    ) -> bool:
        allowed = await self._authorize_impl(
            resource_type, resource_id, uid,
            action=action, tenant_id=tenant_id, group_ids=group_ids,
        )
        abac_blocked = False
        if allowed:
            # 7.4.7: ReBAC 通过后叠加 ABAC 风险收紧 (mode=off 时零开销直接放行)
            from agentportcore.engine.infrastructure.authz.risk_profile import abac_risk_gate
            if not await abac_risk_gate(
                uid=uid, action=action, resource_type=resource_type,
                resource_id=resource_id, tenant_id=tenant_id,
            ):
                allowed = False
                abac_blocked = True
        if not allowed:
            if abac_blocked:
                layer, reason = "abac", "abac_risk_tighten"
            else:
                # 分层归因 (7.9): system/tenant 走 RBAC 入口层, 其余资源走 ReBAC 关系层
                layer = "rbac" if resource_type in ("system", "tenant") else "rebac"
                reason = "pg_adapter_denied"
            record_authz_deny(
                resource_type=resource_type, resource_id=resource_id, uid=uid,
                action=action, tenant_id=tenant_id, layer=layer,
                reason=reason,
            )
        return allowed

    async def _authorize_impl(
        self,
        resource_type: str,
        resource_id: str,
        uid: str,
        *,
        action: str = "read",
        tenant_id: str = "",
        group_ids: list[str] | None = None,
    ) -> bool:
        if resource_type == "system":
            return await self.check_system_action(uid, action)
        if resource_type == "tenant":
            return await self._authorize_tenant(uid, resource_id, action, tenant_id=tenant_id)

        roles = await self._resolve_user_roles(
            resource_type, resource_id, uid, tenant_id=tenant_id, group_ids=group_ids
        )
        if not roles:
            return False
        return any(_role_allows(resource_type, role, action) for role in roles)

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
        group_ids: list[str] | None = None,
        action: str = "read",
    ) -> list[str]:
        if not resource_ids:
            return []

        from sqlalchemy import or_, select

        async with db_manager.read_session() as db:
            subject_filters = [
                (ResourcePermission.subject_type == "user") & (ResourcePermission.subject_id == uid)
            ]
            ancestor_group_ids: list[str] = []
            for gid in (group_ids or []):
                ancestor_group_ids.extend(await self._resolve_group_ancestor_ids(db, gid, tenant_id))
            if ancestor_group_ids:
                subject_filters.append(
                    (ResourcePermission.subject_type == "group")
                    & (ResourcePermission.subject_id.in_(list(dict.fromkeys(ancestor_group_ids))))
                )
            if tenant_id:
                subject_filters.append(
                    (ResourcePermission.subject_type == "tenant")
                    & (ResourcePermission.subject_id == tenant_id)
                )
            subject_clause = or_(*subject_filters)

            direct_stmt = select(ResourcePermission.resource_id, ResourcePermission.role).where(
                ResourcePermission.resource_type == resource_type,
                ResourcePermission.resource_id.in_(resource_ids),
                ResourcePermission.tenant_id == tenant_id,
                subject_clause,
            )
            rows = (await db.execute(direct_stmt)).fetchall()

            allowed: set[str] = set()
            for rid, role in rows:
                if _role_allows(resource_type, role or "viewer", action):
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
                        if _role_allows(resource_type, role or "viewer", action):
                            for kb_id in project_to_kbs.get(int(project_id_str), []):
                                allowed.add(kb_id)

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
        record_authz_grant(
            resource_type=resource_type, resource_id=resource_id,
            subject_type=subject_type, subject_id=subject_id,
            role=role, tenant_id=tenant_id,
        )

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
        record_authz_revoke(
            resource_type=resource_type, resource_id=resource_id,
            subject_type=subject_type, subject_id=subject_id,
        )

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


_permission_adapter: Any = None


def _build_postgres_adapter() -> PostgresPermissionAdapter:
    """复用应用层已初始化的 PostgresPermissionAdapter 单例, 否则新建."""
    try:
        from agentportcore.engine.application import deps as _deps

        if getattr(_deps, "_initialized", False):
            inst = getattr(_deps, "knowledge_acl", None)
            if isinstance(inst, PostgresPermissionAdapter):
                return inst
    except Exception:
        pass
    return PostgresPermissionAdapter()


def _build_authz_service_adapter() -> Any:
    from agentportcore.engine.config.settings import get_settings
    from agentportcore.engine.infrastructure.authz import AuthzServiceAdapter, TTLCache

    s = get_settings()
    shadow = _build_postgres_adapter() if s.authz_service_shadow_enabled else None
    cache = TTLCache(max_size=s.authz_cache_max_size, ttl_seconds=s.authz_cache_ttl_seconds)
    fail_open = s.app_env != "prod" and getattr(s, "dev_fail_open", False)
    deny_pg_recheck = s.app_env != "prod" and getattr(s, "dev_authz_deny_pg_recheck", False)
    return AuthzServiceAdapter(
        base_url=s.authz_service_base_url,
        token=s.authz_service_token,
        timeout=s.authz_service_timeout_seconds,
        cache=cache,
        cache_enabled=s.authz_cache_enabled,
        shadow_adapter=shadow,
        abac_mode=s.authz_service_abac_mode,
        fail_open=fail_open,
        deny_pg_recheck=deny_pg_recheck,
        bypass_actions=getattr(s, "authz_cache_bypass_actions", None),
    )


def _build_memory_adapter() -> Any:
    from agentportcore.engine.infrastructure.authz.memory_adapter import InMemoryPermissionAdapter

    return InMemoryPermissionAdapter()


def get_permission_adapter() -> Any:
    """按 permission_adapter_impl 装配权限适配器 (7.5.2).

    默认 postgres 保持现有行为; 切到 authz_service 时领域/应用层零改动.
    """
    global _permission_adapter
    if _permission_adapter is not None:
        return _permission_adapter
    impl = "postgres"
    try:
        from agentportcore.engine.config.settings import get_settings

        impl = get_settings().permission_adapter_impl
    except Exception:
        pass
    if impl == "authz_service":
        _permission_adapter = _build_authz_service_adapter()
    elif impl == "memory":
        _permission_adapter = _build_memory_adapter()
    else:
        _permission_adapter = _build_postgres_adapter()
    return _permission_adapter


def get_acl_adapter() -> Any:
    """向后兼容入口 — 委托给统一权限适配器."""
    return get_permission_adapter()


def reset_permission_adapter() -> None:
    """重置单例 (仅测试用)."""
    global _permission_adapter
    _permission_adapter = None