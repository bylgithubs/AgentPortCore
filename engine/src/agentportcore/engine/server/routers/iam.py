"""统一权限管理路由 (IAM).

复用现有 PermissionPort (AuthzServiceAdapter / PostgresPermissionAdapter) 与
roles.py 中的角色 / 系统动作矩阵, 为前端控制台提供权限元数据查询、
资源授权 (grant/revoke)、权限校验等统一入口. 不新增任何基础设施.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from agentportcore.engine.domain.value_objects.roles import (
    PRODUCT_ROLES,
    RESOURCE_ROLE_PERMISSIONS,
    ROLE_RANK,
    SYSTEM_ACTION_ROLES,
    SYSTEM_ROLES,
    system_action_allowed,
)
from agentportcore.engine.infrastructure.authz.schema import RESOURCE_TYPES
from agentportcore.engine.infrastructure.postgres.models import AppUser
from agentportcore.engine.infrastructure.postgres.permission_adapter import (
    get_permission_adapter,
)
from agentportcore.engine.server.deps.auth import get_current_user, require_system_action
from agentportcore.engine.server.schemas.iam_schemas import (
    CheckRequest,
    CheckResponse,
    GrantRequest,
    IamMetaResponse,
    MyPermissionsResponse,
    PermissionListResponse,
    PermissionRecord,
    ResourceTypeMeta,
    RevokeRequest,
    RoleMeta,
    SystemActionMeta,
    UserAccessRecord,
)

router = APIRouter(prefix="/iam", tags=["iam"])

# ── 展示层元数据 (标签 / 描述) ────────────────────────────────
_ROLE_LABELS: dict[str, str] = {
    "super_admin": "超级管理员",
    "ops": "运维",
    "support": "技术支持",
    "owner": "所有者",
    "member": "成员",
    "viewer": "查看者",
}

_RESOURCE_LABELS: dict[str, str] = {
    "system": "系统",
    "tenant": "租户",
    "project": "项目",
    "kb": "知识库",
    "agent_instance": "Agent 实例",
    "tool": "工具",
    "skill": "技能",
    "sandbox": "沙箱",
    "mcp": "MCP",
    "minio": "对象存储",
}

_SYSTEM_ACTION_DESCRIPTIONS: dict[str, str] = {
    "system:manage": "系统管理",
    "system:view": "系统查看",
    "user:manage": "用户管理",
    "user:view": "用户查看",
    "tenant:manage": "租户管理",
    "tenant:view": "租户查看",
    "billing:manage": "账单管理",
    "billing:view": "账单查看",
    "audit:view": "审计查看",
    "metrics:view": "指标查看",
    "config:manage": "配置管理",
}

# 走 RBAC 入口层 (users.role + 矩阵), 不写 ReBAC 关系, grant/revoke 接口拒绝
_RBAC_RESOURCE_TYPES = frozenset({"system", "tenant"})
_REBAC_RESOURCE_TYPES = RESOURCE_TYPES - _RBAC_RESOURCE_TYPES


@router.get("/meta", response_model=IamMetaResponse)
async def iam_meta(_: AppUser = Depends(get_current_user)) -> IamMetaResponse:
    system_roles = [
        RoleMeta(name=r, rank=ROLE_RANK.get(r, 0), scope="system", label=_ROLE_LABELS.get(r, r))
        for r in sorted(SYSTEM_ROLES, key=lambda x: -ROLE_RANK.get(x, 0))
    ]
    product_roles = [
        RoleMeta(name=r, rank=ROLE_RANK.get(r, 0), scope="product", label=_ROLE_LABELS.get(r, r))
        for r in sorted(PRODUCT_ROLES, key=lambda x: -ROLE_RANK.get(x, 0))
    ]
    system_actions = [
        SystemActionMeta(
            action=action,
            roles=sorted(allowed, key=lambda x: -ROLE_RANK.get(x, 0)),
            description=_SYSTEM_ACTION_DESCRIPTIONS.get(action, action),
        )
        for action, allowed in SYSTEM_ACTION_ROLES.items()
    ]
    resource_types = [
        ResourceTypeMeta(
            type=t,
            label=_RESOURCE_LABELS.get(t, t),
            roles=sorted(PRODUCT_ROLES, key=lambda x: -ROLE_RANK.get(x, 0))
            if t in _REBAC_RESOURCE_TYPES
            else sorted(SYSTEM_ROLES, key=lambda x: -ROLE_RANK.get(x, 0)),
            managed_by="rbac" if t in _RBAC_RESOURCE_TYPES else "rebac",
        )
        for t in RESOURCE_TYPES
    ]
    return IamMetaResponse(
        system_roles=system_roles,
        product_roles=product_roles,
        system_actions=system_actions,
        resource_types=resource_types,
        subject_types=["user", "group", "tenant", "agent"],
        resource_role_permissions={
            role: sorted(perms) for role, perms in RESOURCE_ROLE_PERMISSIONS.items()
        },
    )


@router.get("/me/permissions", response_model=MyPermissionsResponse)
async def my_permissions(user: AppUser = Depends(get_current_user)) -> MyPermissionsResponse:
    actions = [action for action in SYSTEM_ACTION_ROLES if system_action_allowed(action, user.role)]
    return MyPermissionsResponse(uid=user.uid, role=user.role, system_actions=actions)


@router.get("/permissions", response_model=PermissionListResponse)
async def list_permissions(
    resource_type: str = Query(...),
    resource_id: str = Query(...),
    _: AppUser = Depends(require_system_action("system:view")),
) -> PermissionListResponse:
    if resource_type not in RESOURCE_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"未知资源类型: {resource_type}")
    rows = await get_permission_adapter().list_permissions(resource_type, resource_id)
    items = [
        PermissionRecord(
            resource_type=r.get("resource_type", resource_type),
            resource_id=r.get("resource_id", resource_id),
            subject_type=r.get("subject_type", ""),
            subject_id=r.get("subject_id", ""),
            role=r.get("role", ""),
            created_at=(
                r["created_at"].isoformat()
                if r.get("created_at") and hasattr(r["created_at"], "isoformat")
                else str(r.get("created_at") or "")
            ),
        )
        for r in rows
    ]
    return PermissionListResponse(resource_type=resource_type, resource_id=resource_id, items=items)


@router.post("/permissions", response_model=PermissionRecord)
async def grant_permission(
    req: GrantRequest,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> PermissionRecord:
    if req.resource_type not in _REBAC_RESOURCE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"资源类型 {req.resource_type} 走 RBAC 管理, 不支持 ReBAC 授权",
        )
    tenant_id = req.tenant_id or user.tenant_id
    await get_permission_adapter().grant(
        resource_type=req.resource_type,
        resource_id=req.resource_id,
        subject_type=req.subject_type,
        subject_id=req.subject_id,
        role=req.role,
        tenant_id=tenant_id,
    )
    return PermissionRecord(
        resource_type=req.resource_type,
        resource_id=req.resource_id,
        subject_type=req.subject_type,
        subject_id=req.subject_id,
        role=req.role,
    )


@router.delete("/permissions")
async def revoke_permission(
    req: RevokeRequest,
    _: AppUser = Depends(require_system_action("system:manage")),
) -> dict[str, object]:
    if req.resource_type not in _REBAC_RESOURCE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"资源类型 {req.resource_type} 走 RBAC 管理, 不支持 ReBAC 撤权",
        )
    await get_permission_adapter().revoke(
        resource_type=req.resource_type,
        resource_id=req.resource_id,
        subject_type=req.subject_type,
        subject_id=req.subject_id,
    )
    return {"revoked": True}


@router.get("/users/{uid}/access", response_model=list[UserAccessRecord])
async def user_resource_access(
    uid: str,
    resource_type: str = Query(...),
    _: AppUser = Depends(require_system_action("system:view")),
) -> list[UserAccessRecord]:
    if resource_type not in _REBAC_RESOURCE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"资源类型 {resource_type} 不支持访问记录查询",
        )
    from agentportcore.engine.server.deps.knowledge_auth import _resolve_user_tenant

    tenant_id = await _resolve_user_tenant(uid)
    rows = await get_permission_adapter().get_user_resource_access(
        uid, resource_type=resource_type, tenant_id=tenant_id
    )
    return [
        UserAccessRecord(resource_type=r.resource_type, resource_id=r.resource_id, role=r.role)
        for r in rows
    ]


@router.post("/check", response_model=CheckResponse)
async def check_permission(
    req: CheckRequest,
    user: AppUser = Depends(get_current_user),
) -> CheckResponse:
    target_uid = req.uid or user.uid
    if req.resource_type == "system":
        allow = system_action_allowed(req.action, user.role) if target_uid == user.uid else False
        return CheckResponse(
            resource_type=req.resource_type,
            resource_id=req.resource_id,
            action=req.action,
            uid=target_uid,
            allow=allow,
            reason="" if allow else "system_action_denied",
        )
    from agentportcore.engine.server.deps.knowledge_auth import (
        _resolve_user_group_ids,
        _resolve_user_tenant,
    )

    tenant_id = await _resolve_user_tenant(target_uid)
    group_ids = await _resolve_user_group_ids(target_uid, tenant_id)
    allow = await get_permission_adapter().authorize(
        req.resource_type,
        req.resource_id,
        target_uid,
        action=req.action,
        tenant_id=tenant_id,
        group_ids=group_ids,
    )
    return CheckResponse(
        resource_type=req.resource_type,
        resource_id=req.resource_id,
        action=req.action,
        uid=target_uid,
        allow=allow,
        reason="" if allow else "rebac_denied",
    )