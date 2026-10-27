from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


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
class ACLPort(Protocol):
    async def get_user_kb_access(self, uid: str, tenant_id: str | None = None) -> list[KBAccess]: ...

    async def authorize_kb(self, kb_id: str, uid: str, action: str = "read") -> bool: ...

    async def filter_readable_kbs(self, kb_ids: list[str], uid: str) -> list[str]: ...

    async def check_instance_access(
        self,
        instance_id: str,
        uid: str,
        tenant_id: str,
        department_id: str = "",
        action: str = "read",
    ) -> bool:
        """AgentConfigInstance 实例级权限校验 — 与 SharePolicy 协作."""
        ...

    async def filter_instances(
        self,
        instance_ids: list[str],
        uid: str,
        tenant_id: str,
        department_id: str = "",
    ) -> list[str]:
        """按 ACL 过滤实例 ID 列表."""
        ...
