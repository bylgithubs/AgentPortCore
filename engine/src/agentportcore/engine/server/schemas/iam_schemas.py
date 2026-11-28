from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SubjectType = Literal["user", "group", "tenant", "agent"]
ResourceRole = Literal["owner", "member", "viewer"]


class RoleMeta(BaseModel):
    name: str
    rank: int
    scope: Literal["system", "product"]
    label: str


class SystemActionMeta(BaseModel):
    action: str
    roles: list[str]
    description: str


class ResourceTypeMeta(BaseModel):
    type: str
    label: str
    roles: list[str]
    managed_by: Literal["rebac", "rbac"]


class IamMetaResponse(BaseModel):
    system_roles: list[RoleMeta]
    product_roles: list[RoleMeta]
    system_actions: list[SystemActionMeta]
    resource_types: list[ResourceTypeMeta]
    subject_types: list[str]
    resource_role_permissions: dict[str, list[str]]


class MyPermissionsResponse(BaseModel):
    uid: str
    role: str
    system_actions: list[str]


class PermissionRecord(BaseModel):
    resource_type: str
    resource_id: str
    subject_type: str
    subject_id: str
    role: str
    created_at: str = ""


class PermissionListResponse(BaseModel):
    resource_type: str
    resource_id: str
    items: list[PermissionRecord]


class GrantRequest(BaseModel):
    resource_type: str
    resource_id: str
    subject_type: SubjectType
    subject_id: str
    role: ResourceRole
    tenant_id: str = Field(default="", description="资源所属租户, 为空时取当前用户租户")


class RevokeRequest(BaseModel):
    resource_type: str
    resource_id: str
    subject_type: SubjectType
    subject_id: str


class UserAccessRecord(BaseModel):
    resource_type: str
    resource_id: str
    role: str


class CheckRequest(BaseModel):
    resource_type: str
    resource_id: str
    action: str = "read"
    uid: str = Field(default="", description="为空时校验当前用户")


class CheckResponse(BaseModel):
    resource_type: str
    resource_id: str
    action: str
    uid: str
    allow: bool
    reason: str = ""