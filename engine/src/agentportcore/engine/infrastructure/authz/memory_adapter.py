from __future__ import annotations

from agentportcore.engine.domain.ports.acl import ACLPort, ResourceAccess
from agentportcore.engine.domain.value_objects.roles import system_action_allowed
from agentportcore.engine.infrastructure.authz.schema import role_permissions


class InMemoryPermissionAdapter(ACLPort):
    """零依赖内存 ReBAC 适配器 (dev/local 启动 + 契约测试, 7.5.2).

    行为与 PostgresPermissionAdapter 对齐: 直接授权 + 组祖先链递归 + project→kb 继承,
    角色→动作统一查 role_permissions 矩阵. 组树 / kb→project 映射由测试辅助方法注入.
    """

    def __init__(self) -> None:
        # (resource_type, resource_id, subject_type, subject_id) -> role
        self._grants: dict[tuple[str, str, str, str], str] = {}
        self._system_roles: dict[str, str] = {}  # uid -> global role
        self._group_parents: dict[str, str] = {}  # group_id -> parent_group_id
        self._kb_project: dict[str, str] = {}  # kb_id -> project_id

    def set_user_role(self, uid: str, role: str) -> None:
        self._system_roles[uid] = role

    def set_group_parent(self, group_id: str, parent_id: str) -> None:
        """测试辅助: 构造组嵌套树 (parent_id 为空串表示根组)."""
        if parent_id:
            self._group_parents[group_id] = parent_id
        else:
            self._group_parents.pop(group_id, None)

    def set_kb_project(self, kb_id: str, project_id: str) -> None:
        """测试辅助: 建立 kb → project 归属, 用于 project→kb 权限继承."""
        self._kb_project[kb_id] = project_id

    def _expand_group_ancestors(self, group_ids: list[str]) -> set[str]:
        """展开组及其祖先链 (含自身), 带环检测, 与 PG 适配器 _resolve_group_ancestor_ids 对齐."""
        result: set[str] = set()
        for gid in group_ids:
            current: str | None = gid
            seen: set[str] = set()
            while current and current not in seen:
                seen.add(current)
                result.add(current)
                current = self._group_parents.get(current)
        return result

    async def _resolve_user_roles(
        self, resource_type: str, resource_id: str, uid: str, *,
        tenant_id: str, group_ids: list[str] | None,
    ) -> set[str]:
        """解析用户对资源的所有角色 (直接 / 组祖先 / 租户 / project 继承), 与 PG 适配器口径对齐."""
        ancestor_groups = self._expand_group_ancestors(group_ids or [])
        roles: set[str] = set()

        def _matches(st: str, sid: str) -> bool:
            return (
                (st == "user" and sid == uid)
                or (st == "tenant" and tenant_id and sid == tenant_id)
                or (st == "group" and ancestor_groups and sid in ancestor_groups)
            )

        for (rt, rid, st, sid), role in self._grants.items():
            if rt == resource_type and rid == resource_id and _matches(st, sid):
                roles.add(role)

        if resource_type == "kb":
            project_id = self._kb_project.get(resource_id)
            if project_id is not None:
                for (rt, rid, st, sid), role in self._grants.items():
                    if rt == "project" and rid == project_id and _matches(st, sid):
                        roles.add(role)
        return roles

    async def check_system_action(self, uid: str, action: str) -> bool:
        role = self._system_roles.get(uid)
        if not role:
            return False
        return system_action_allowed(action, role)

    async def get_user_resource_access(
        self, uid: str, *, resource_type: str, tenant_id: str
    ) -> list[ResourceAccess]:
        out: list[ResourceAccess] = []
        for (rt, rid, st, sid), role in self._grants.items():
            if rt == resource_type and st == "user" and sid == uid:
                out.append(ResourceAccess(resource_type=resource_type, resource_id=rid, role=role))
        return out

    async def authorize(
        self, resource_type: str, resource_id: str, uid: str, *,
        action: str = "read", tenant_id: str = "", group_ids: list[str] | None = None,
    ) -> bool:
        if resource_type == "system":
            return await self.check_system_action(uid, action)
        roles = await self._resolve_user_roles(
            resource_type, resource_id, uid, tenant_id=tenant_id, group_ids=group_ids
        )
        return any(action in role_permissions(resource_type, r) for r in roles)

    async def filter_readable(
        self, resource_type: str, resource_ids: list[str], uid: str, *,
        tenant_id: str = "", group_ids: list[str] | None = None, action: str = "read",
    ) -> list[str]:
        if not resource_ids:
            return []
        allowed: set[str] = set()
        for rid in resource_ids:
            if await self.authorize(
                resource_type, rid, uid, action=action,
                tenant_id=tenant_id, group_ids=group_ids,
            ):
                allowed.add(rid)
        return [rid for rid in resource_ids if rid in allowed]

    async def grant(
        self, resource_type: str, resource_id: str, subject_type: str,
        subject_id: str, role: str, *, tenant_id: str,
    ) -> None:
        self._grants[(resource_type, resource_id, subject_type, subject_id)] = role

    async def revoke(
        self, resource_type: str, resource_id: str, subject_type: str, subject_id: str,
    ) -> None:
        self._grants.pop((resource_type, resource_id, subject_type, subject_id), None)

    async def list_permissions(self, resource_type: str, resource_id: str) -> list[dict]:
        out: list[dict] = []
        for (rt, rid, st, sid), role in self._grants.items():
            if rt == resource_type and rid == resource_id:
                out.append({
                    "resource_type": rt, "resource_id": rid,
                    "subject_type": st, "subject_id": sid, "role": role,
                })
        return out