from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass
class ResourceAccess:
    resource_type: str
    resource_id: str
    role: str


@dataclass
class KBAccess:
    kb_id: str
    role: str


class PermissionDenied(Exception):
    def __init__(self, resource: str, uid: str, action: str = "access") -> None:
        self.resource = resource
        self.uid = uid
        self.action = action
        super().__init__(f"user {uid} does not have permission to {action} {resource}")


@runtime_checkable
class PermissionPort(Protocol):
    """统一资源权限端口 (ReBAC).

    替代旧 ACLPort — 同时支持知识库、AgentConfigInstance 等所有资源类型,
    并支持 user/group/tenant 三种主体与 project→kb 权限继承.
    group_ids 为用户所属组列表 (含嵌套祖先组由适配器内部展开), 数据源自 group_members (SCIM 同步).
    """

    async def get_user_resource_access(
        self,
        uid: str,
        *,
        resource_type: str,
        tenant_id: str,
    ) -> list[ResourceAccess]:
        """查询某用户对指定资源类型的所有直接访问记录 (含继承自 project 的权限)."""
        ...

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
        """判断用户能否对资源执行指定操作."""
        ...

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
        """从一批资源 ID 中过滤出用户可读的子集."""
        ...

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
        """授予主体对资源的角色权限."""
        ...

    async def revoke(
        self,
        resource_type: str,
        resource_id: str,
        subject_type: str,
        subject_id: str,
    ) -> None:
        """撤销主体对资源的权限."""
        ...

    async def list_permissions(
        self,
        resource_type: str,
        resource_id: str,
    ) -> list[dict]:
        """列出资源的所有授权记录."""
        ...


@runtime_checkable
class ACLPort(PermissionPort, Protocol):
    """向后兼容别名 — 旧代码引用 ACLPort 时仍可用."""
    ...
