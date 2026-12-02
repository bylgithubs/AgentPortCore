from __future__ import annotations

from agentportcore.engine.domain.ports.acl import ACLPort, ResourceAccess
from agentportcore.engine.domain.value_objects.roles import system_action_allowed
from agentportcore.engine.infrastructure.authz.schema import role_permissions


def _role_allows(resource_type: str, role: str, action: str) -> bool:
    return action in role_permissions(resource_type, role)


class InMemoryPermissionAdapter(ACLPort):
    """零依赖内存 ReBAC 适配器 (dev/local 启动 + 契约测试, 7.5.2).

    行为与 PostgresPermissionAdapter 对齐 (直接授权 + 角色→动作矩阵),
    不含 project→kb 继承 / 组祖先链递归 (简化实现, 仅用于无外部依赖场景).
    """

    def __init__(self) -> None:
        # (resource_type, resource_id, subject_type, subject_id) -> role
        self._grants: dict[tuple[str, str, str, str], str] = {}
        self._system_roles: dict[str, str] = {}  # uid -> global role

    def set_user_role(self, uid: str, role: str) -> None:
        self._system_roles[uid] = role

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
        roles: set[str] = set()
        group_id_set = set(group_ids or [])
        for (rt, rid, st, sid), role in self._grants.items():
            if rt == resource_type and rid == resource_id:
                if (st == "user" and sid == uid) or (st == "tenant" and tenant_id and sid == tenant_id) or (st == "group" and group_id_set and sid in group_id_set):
                    roles.add(role)
        return any(_role_allows(resource_type, r, action) for r in roles)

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
