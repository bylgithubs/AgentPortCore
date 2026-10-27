from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ShareScope(StrEnum):
    PRIVATE = "private"
    DEPARTMENT = "department"
    TENANT = "tenant"
    PUBLIC = "public"


@dataclass(frozen=True)
class SharePolicy:
    """AgentConfigInstance 的共享策略."""

    scope: ShareScope = ShareScope.PRIVATE
    allowed_user_ids: list[str] = field(default_factory=list)
    allowed_department_ids: list[str] = field(default_factory=list)

    def is_visible_to(
        self,
        user_id: str,
        department_id: str,
        tenant_id: str,
    ) -> bool:
        if self.scope == ShareScope.PUBLIC:
            return True
        if self.scope == ShareScope.TENANT:
            return True
        if self.scope == ShareScope.DEPARTMENT:
            return bool(department_id) and department_id in self.allowed_department_ids
        if self.scope == ShareScope.PRIVATE:
            return user_id in self.allowed_user_ids
        return False

    def with_scope(self, scope: ShareScope) -> SharePolicy:
        return SharePolicy(
            scope=scope,
            allowed_user_ids=list(self.allowed_user_ids),
            allowed_department_ids=list(self.allowed_department_ids),
        )

    def with_user(self, user_id: str) -> SharePolicy:
        users = list(self.allowed_user_ids)
        if user_id not in users:
            users.append(user_id)
        return SharePolicy(
            scope=self.scope,
            allowed_user_ids=users,
            allowed_department_ids=list(self.allowed_department_ids),
        )

    def with_department(self, dept_id: str) -> SharePolicy:
        depts = list(self.allowed_department_ids)
        if dept_id not in depts:
            depts.append(dept_id)
        return SharePolicy(
            scope=self.scope,
            allowed_user_ids=list(self.allowed_user_ids),
            allowed_department_ids=depts,
        )
