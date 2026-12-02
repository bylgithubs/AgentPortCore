from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SubjectType = Literal["user", "group", "tenant", "agent"]
ResourceRole = Literal["owner", "member", "viewer"]
AbacMode = Literal["off", "log_only", "enforce"]
RiskLevel = Literal["low", "elevated", "high"]
Classification = Literal["public", "internal", "confidential", "restricted"]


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


class GroupMeta(BaseModel):
    """用户组元数据 (数据源: groups 表).

    组可由 SSO/SCIM 同步写入, 也可由控制台手动 CRUD (便于测试与本地管理);
    作为 ReBAC 授权的 group 主体可选列表.
    """

    id: str
    name: str
    tenant_id: str
    parent_id: str | None = None
    external_id: str | None = None
    member_count: int = 0


class GroupMemberRecord(BaseModel):
    uid: str
    username: str
    tenant_id: str


# ── 用户组 CRUD ────────────────────────────────────────────────
class GroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    tenant_id: str = Field(default="", description="为空时取当前用户租户")
    parent_id: str | None = Field(default=None, description="父组 ID, 为空表示顶级组")


class GroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    parent_id: str | None = Field(default=None, description="父组 ID; 传空字符串 '' 表示清空父组")


class GroupMemberAdd(BaseModel):
    uid: str = Field(..., min_length=1)


# ── ABAC 动态约束管理 ──────────────────────────────────────────
class AbacPolicyResponse(BaseModel):
    id: str
    raw: str
    source: Literal["opa", "builtin"] = "opa"


class AbacPolicyUpdate(BaseModel):
    policy: str = Field(..., min_length=1, description="完整 rego 策略文本 (package agentportcore.authz)")


class AbacModeResponse(BaseModel):
    mode: AbacMode
    default_mode: str = ""
    applied: bool = True


class AbacModeUpdate(BaseModel):
    mode: AbacMode


class RiskProfileRecord(BaseModel):
    subject_type: str
    subject_id: str
    tenant_id: str
    risk_level: str
    reason: str = ""
    updated_at: str = ""


class RiskProfileUpsert(BaseModel):
    risk_level: RiskLevel
    reason: str = Field(default="manual_adjust", description="手动调整原因")
    subject_type: str = Field(default="user")
    tenant_id: str = Field(default="")


class ClassificationUpdate(BaseModel):
    resource_type: Literal["kb", "project"]
    resource_id: str = Field(..., min_length=1)
    classification: Classification
