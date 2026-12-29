"""统一权限管理路由 (IAM).

复用现有 PermissionPort (AuthzServiceAdapter / PostgresPermissionAdapter) 与
roles.py 中的角色 / 系统动作矩阵, 为前端控制台提供权限元数据查询、
资源授权 (grant/revoke)、权限校验、用户组 CRUD、ABAC 动态约束管理等统一入口.
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger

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
    AbacModeResponse,
    AbacModeUpdate,
    AbacPolicyResponse,
    AbacPolicyUpdate,
    CheckRequest,
    CheckResponse,
    ClassificationUpdate,
    GrantRequest,
    GroupCreate,
    GroupMemberAdd,
    GroupMemberRecord,
    GroupMeta,
    GroupUpdate,
    IamMetaResponse,
    MatrixEntry,
    MatrixSnapshotResponse,
    MatrixValuesUpdate,
    MyPermissionsResponse,
    PermissionListResponse,
    PermissionRecord,
    ResourceTypeMeta,
    RevokeRequest,
    RiskProfileRecord,
    RiskProfileUpsert,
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
        for action, allowed in sorted(_effective_system_actions().items())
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
            role: sorted(perms)
            for role, perms in _effective_default_resource_permissions().items()
        },
    )


@router.get("/me/permissions", response_model=MyPermissionsResponse)
async def my_permissions(user: AppUser = Depends(get_current_user)) -> MyPermissionsResponse:
    actions = [
        action
        for action in sorted(_effective_system_actions())
        if system_action_allowed(action, user.role)
    ]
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


@router.get("/groups", response_model=list[GroupMeta])
async def list_groups(
    tenant_id: str = Query("", description="租户 ID, 为空时取当前用户租户"),
    _: AppUser = Depends(require_system_action("system:view")),
) -> list[GroupMeta]:
    """列出用户组 (数据源 groups 表, 由 SCIM/SSO 同步写入).

    仅只读展示: 组生命周期由 IdP 管理, 控制台不提供组 CRUD.
    member_count 为该组直属成员数 (group_members 表).
    """
    from sqlalchemy import func, select

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import Group, GroupMember

    scope_tenant = tenant_id or _.tenant_id
    if not scope_tenant:
        return []
    async with db_manager.read_session() as db:
        member_subq = (
            select(GroupMember.group_id, func.count(GroupMember.uid).label("cnt"))
            .where(GroupMember.tenant_id == scope_tenant)
            .group_by(GroupMember.group_id)
            .subquery()
        )
        stmt = (
            select(
                Group.id,
                Group.name,
                Group.tenant_id,
                Group.parent_id,
                Group.external_id,
                func.coalesce(member_subq.c.cnt, 0),
            )
            .select_from(Group)
            .outerjoin(member_subq, member_subq.c.group_id == Group.id)
            .where(Group.tenant_id == scope_tenant, Group.is_deleted.is_(False))
            .order_by(Group.name)
        )
        rows = await db.execute(stmt)
        return [
            GroupMeta(
                id=r[0],
                name=r[1],
                tenant_id=r[2],
                parent_id=r[3],
                external_id=r[4],
                member_count=int(r[5] or 0),
            )
            for r in rows.all()
        ]


@router.get("/groups/{group_id}/members", response_model=list[GroupMemberRecord])
async def list_group_members(
    group_id: str,
    _: AppUser = Depends(require_system_action("system:view")),
) -> list[GroupMemberRecord]:
    """列出指定用户组的直属成员 (数据源 group_members 表)."""
    from sqlalchemy import select

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AppUser, GroupMember

    async with db_manager.read_session() as db:
        stmt = (
            select(AppUser.uid, AppUser.username, AppUser.tenant_id)
            .select_from(GroupMember)
            .join(AppUser, AppUser.uid == GroupMember.uid)
            .where(GroupMember.group_id == group_id)
            .order_by(AppUser.username)
        )
        rows = await db.execute(stmt)
        return [
            GroupMemberRecord(uid=r[0], username=r[1], tenant_id=r[2])
            for r in rows.all()
        ]


# ──────────────────────────────────────────────────────────────
# 内部辅助: SpiceDB 组结构边增量同步 / OPA 策略读写 (容错不阻塞主流程)
# ──────────────────────────────────────────────────────────────
async def _spicedb_sync_relationship(rel: dict, *, delete: bool = False) -> None:
    """增量写/删一条 SpiceDB 关系. 与 full_sync 行为对齐, 异常仅告警不阻塞 PG."""
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.authz.spicedb_client import SpiceDBClient

        s = get_settings()
        client = SpiceDBClient(s.spicedb_http_url, token=s.spicedb_token, timeout=5.0)
        try:
            if delete:
                await client.write_relationships(deletes=[rel])
            else:
                await client.write_relationships(writes=[rel])
        finally:
            await client.aclose()
    except Exception as exc:
        logger.warning(f"[iam] spicedb sync skipped (delete={delete}): {exc}")


def _invalidate_authz_cache() -> None:
    """授权变更后清空本地权限缓存, 避免旧决策命中."""
    try:
        adapter = get_permission_adapter()
        cache = getattr(adapter, "_cache", None)
        if cache is not None:
            cache.clear()
    except Exception:
        pass


def _opa_base_url() -> str:
    from agentportcore.engine.config.settings import get_settings

    return get_settings().opa_url.rstrip("/")


async def _opa_get_policy_raw() -> str:
    import httpx

    async with httpx.AsyncClient(timeout=5.0) as c:
        resp = await c.get(f"{_opa_base_url()}/v1/policies/agentportcore.authz")
    if resp.status_code == 404:
        return ""
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"OPA 读取策略失败 HTTP {resp.status_code}: {resp.text[:200]}",
        )
    return (resp.json().get("result") or {}).get("raw", "")


async def _opa_put_policy_raw(policy: str) -> None:
    import httpx

    async with httpx.AsyncClient(timeout=5.0) as c:
        resp = await c.put(
            f"{_opa_base_url()}/v1/policies/agentportcore.authz",
            content=policy,
            headers={"Content-Type": "text/plain"},
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"OPA 策略校验失败: {resp.text[:500]}",
        )


# ── 用户组 CRUD ────────────────────────────────────────────────
@router.post("/groups", response_model=GroupMeta)
async def create_group(
    req: GroupCreate,
    user: AppUser = Depends(require_system_action("user:manage")),
) -> GroupMeta:
    """创建用户组. 写 PG 后同步 SpiceDB group#parent 结构边 (便于 ReBAC 组授权立即生效)."""
    from sqlalchemy import select

    from agentportcore.engine.infrastructure.authz.schema import build_relationship
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import Group

    tenant_id = req.tenant_id or user.tenant_id
    if not tenant_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少租户信息")
    parent_id = req.parent_id or None
    group_id = f"grp_{secrets.token_hex(6)}"
    async with db_manager.session() as db:
        if parent_id:
            prow = await db.execute(
                select(Group).where(Group.id == parent_id, Group.is_deleted.is_(False))
            )
            if prow.scalar_one_or_none() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="父组不存在")
            if parent_id == group_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能将自身设为父组")
        db.add(Group(id=group_id, tenant_id=tenant_id, name=req.name, parent_id=parent_id))
        await db.commit()
    if parent_id:
        await _spicedb_sync_relationship(
            build_relationship("group", group_id, "parent", "group", parent_id, subject_relation="")
        )
    return GroupMeta(
        id=group_id, name=req.name, tenant_id=tenant_id, parent_id=parent_id, member_count=0
    )


@router.patch("/groups/{group_id}", response_model=GroupMeta)
async def update_group(
    group_id: str,
    req: GroupUpdate,
    _: AppUser = Depends(require_system_action("user:manage")),
) -> GroupMeta:
    """更新组名 / 父组. 改父组时同步增删 SpiceDB group#parent 边."""
    from sqlalchemy import select

    from agentportcore.engine.infrastructure.authz.schema import build_relationship
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import Group

    async with db_manager.session() as db:
        row = await db.execute(
            select(Group).where(Group.id == group_id, Group.is_deleted.is_(False))
        )
        g = row.scalar_one_or_none()
        if g is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="组不存在")
        old_parent = g.parent_id
        if req.name is not None:
            g.name = req.name
        if req.parent_id is not None:
            new_parent = req.parent_id or None
            if new_parent == group_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能将自身设为父组")
            if new_parent:
                prow = await db.execute(
                    select(Group).where(Group.id == new_parent, Group.is_deleted.is_(False))
                )
                if prow.scalar_one_or_none() is None:
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="父组不存在")
            g.parent_id = new_parent
        await db.commit()
        # 读回最新值 (含 member_count 不便在此聚合, 置 0 由前端刷新)
        row = await db.execute(select(Group).where(Group.id == group_id))
        g = row.scalar_one()
        new_parent = g.parent_id
    if old_parent != new_parent:
        if old_parent:
            await _spicedb_sync_relationship(
                build_relationship("group", group_id, "parent", "group", old_parent, subject_relation=""),
                delete=True,
            )
        if new_parent:
            await _spicedb_sync_relationship(
                build_relationship("group", group_id, "parent", "group", new_parent, subject_relation="")
            )
    _invalidate_authz_cache()
    return GroupMeta(
        id=g.id, name=g.name, tenant_id=g.tenant_id, parent_id=g.parent_id,
        external_id=g.external_id, member_count=0,
    )


@router.delete("/groups/{group_id}")
async def delete_group(
    group_id: str,
    _: AppUser = Depends(require_system_action("user:manage")),
) -> dict[str, object]:
    """软删除组 + 清成员 + 清 SpiceDB 组结构边."""
    from sqlalchemy import delete, select, update

    from agentportcore.engine.infrastructure.authz.schema import build_relationship
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import Group, GroupMember

    async with db_manager.session() as db:
        row = await db.execute(
            select(Group).where(Group.id == group_id, Group.is_deleted.is_(False))
        )
        g = row.scalar_one_or_none()
        if g is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="组不存在")
        mrows = await db.execute(select(GroupMember.uid).where(GroupMember.group_id == group_id))
        member_uids = [r[0] for r in mrows.all()]
        await db.execute(update(Group).where(Group.id == group_id).values(is_deleted=True))
        await db.execute(delete(GroupMember).where(GroupMember.group_id == group_id))
        await db.commit()
        parent_id = g.parent_id
    for uid in member_uids:
        await _spicedb_sync_relationship(
            build_relationship("group", group_id, "member", "user", uid), delete=True
        )
    if parent_id:
        await _spicedb_sync_relationship(
            build_relationship("group", group_id, "parent", "group", parent_id, subject_relation=""),
            delete=True,
        )
    _invalidate_authz_cache()
    return {"deleted": True, "id": group_id}


@router.post("/groups/{group_id}/members", response_model=GroupMemberRecord)
async def add_group_member(
    group_id: str,
    req: GroupMemberAdd,
    _: AppUser = Depends(require_system_action("user:manage")),
) -> GroupMemberRecord:
    """添加组成员. 写 PG group_members 后同步 SpiceDB group#member 边."""
    from sqlalchemy import select

    from agentportcore.engine.infrastructure.authz.schema import build_relationship
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AppUser, Group, GroupMember

    async with db_manager.session() as db:
        grow = await db.execute(
            select(Group).where(Group.id == group_id, Group.is_deleted.is_(False))
        )
        if grow.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="组不存在")
        urow = await db.execute(select(AppUser).where(AppUser.uid == req.uid))
        u = urow.scalar_one_or_none()
        if u is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
        exist = await db.execute(
            select(GroupMember).where(
                GroupMember.group_id == group_id, GroupMember.uid == req.uid
            )
        )
        if exist.scalar_one_or_none() is None:
            import uuid

            db.add(
                GroupMember(
                    id=uuid.uuid4().hex,
                    group_id=group_id,
                    uid=req.uid,
                    tenant_id=u.tenant_id or "global",
                )
            )
            await db.commit()
        member = GroupMemberRecord(uid=u.uid, username=u.username, tenant_id=u.tenant_id or "global")
    await _spicedb_sync_relationship(build_relationship("group", group_id, "member", "user", req.uid))
    _invalidate_authz_cache()
    return member


@router.delete("/groups/{group_id}/members/{uid}")
async def remove_group_member(
    group_id: str,
    uid: str,
    _: AppUser = Depends(require_system_action("user:manage")),
) -> dict[str, object]:
    """移除组成员 + 同步删 SpiceDB group#member 边."""
    from sqlalchemy import delete, select

    from agentportcore.engine.infrastructure.authz.schema import build_relationship
    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import Group, GroupMember

    async with db_manager.session() as db:
        grow = await db.execute(
            select(Group).where(Group.id == group_id, Group.is_deleted.is_(False))
        )
        if grow.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="组不存在")
        await db.execute(
            delete(GroupMember).where(GroupMember.group_id == group_id, GroupMember.uid == uid)
        )
        await db.commit()
    await _spicedb_sync_relationship(
        build_relationship("group", group_id, "member", "user", uid), delete=True
    )
    _invalidate_authz_cache()
    return {"removed": True, "group_id": group_id, "uid": uid}


# ── ABAC 动态约束管理 ──────────────────────────────────────────
@router.get("/abac/policy", response_model=AbacPolicyResponse)
async def get_abac_policy(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> AbacPolicyResponse:
    """获取 OPA 当前生效的 rego 策略文本."""
    raw = await _opa_get_policy_raw()
    return AbacPolicyResponse(id="agentportcore.authz", raw=raw, source="opa")


@router.put("/abac/policy", response_model=AbacPolicyResponse)
async def update_abac_policy(
    req: AbacPolicyUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> AbacPolicyResponse:
    """推送新 rego 策略到 OPA, 热生效 (无需重启)."""
    await _opa_put_policy_raw(req.policy)
    logger.info(f"[iam] ABAC policy updated by {user.uid}")
    return AbacPolicyResponse(id="agentportcore.authz", raw=req.policy, source="opa")


@router.post("/abac/policy/reload", response_model=AbacPolicyResponse)
async def reload_abac_policy(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> AbacPolicyResponse:
    """用引擎内置 OPA_POLICY (schema.py) 覆盖 OPA, 恢复默认策略."""
    from agentportcore.engine.infrastructure.authz.schema import OPA_POLICY

    await _opa_put_policy_raw(OPA_POLICY)
    return AbacPolicyResponse(id="agentportcore.authz", raw=OPA_POLICY, source="builtin")


@router.get("/abac/mode", response_model=AbacModeResponse)
async def get_abac_mode(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> AbacModeResponse:
    """获取当前 ABAC 运行模式 (off/log_only/enforce)."""
    adapter = get_permission_adapter()
    mode = getattr(adapter, "_abac_mode", "off")
    try:
        from agentportcore.engine.config.settings import get_settings

        default_mode = get_settings().authz_service_abac_mode
    except Exception:
        default_mode = ""
    return AbacModeResponse(mode=mode, default_mode=default_mode)


@router.patch("/abac/mode", response_model=AbacModeResponse)
async def set_abac_mode(
    req: AbacModeUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> AbacModeResponse:
    """动态切换 ABAC 运行模式, 立即生效 (无需重启)."""
    adapter = get_permission_adapter()
    if hasattr(adapter, "_abac_mode"):
        adapter._abac_mode = req.mode
    _invalidate_authz_cache()
    logger.info(f"[iam] ABAC mode switched to '{req.mode}' by {user.uid}")
    return AbacModeResponse(mode=req.mode, default_mode=req.mode, applied=True)


@router.get("/abac/risk-profiles", response_model=list[RiskProfileRecord])
async def list_risk_profiles(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> list[RiskProfileRecord]:
    """列出主体风险画像 (ABAC 主体属性供给)."""
    from sqlalchemy import select

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import RiskProfile

    async with db_manager.read_session() as db:
        rows = await db.execute(select(RiskProfile).order_by(RiskProfile.updated_at.desc()))
        out: list[RiskProfileRecord] = []
        for r in rows.scalars().all():
            out.append(
                RiskProfileRecord(
                    subject_type=r.subject_type,
                    subject_id=r.subject_id,
                    tenant_id=r.tenant_id,
                    risk_level=r.risk_level,
                    reason=r.reason or "",
                    updated_at=r.updated_at.isoformat() if r.updated_at else "",
                )
            )
        return out


@router.put("/abac/risk-profiles/{subject_type}/{subject_id}", response_model=RiskProfileRecord)
async def upsert_risk_profile(
    subject_type: str,
    subject_id: str,
    req: RiskProfileUpsert,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> RiskProfileRecord:
    """手动设置主体 risk_level (可升可降), 便于测试 ABAC 风险收紧."""
    from agentportcore.engine.infrastructure.authz.risk_profile import set_risk_level

    tenant_id = req.tenant_id or user.tenant_id or "global"
    level = await set_risk_level(
        subject_id, req.risk_level, reason=req.reason, tenant_id=tenant_id, subject_type=subject_type
    )
    return RiskProfileRecord(
        subject_type=subject_type, subject_id=subject_id, tenant_id=tenant_id,
        risk_level=level, reason=req.reason,
    )


@router.put("/abac/classification")
async def set_resource_classification(
    req: ClassificationUpdate,
    _: AppUser = Depends(require_system_action("system:manage")),
) -> dict[str, object]:
    """设置资源密级 (kb/project), 驱动 ABAC 数据策略收紧."""
    from sqlalchemy import update

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase, Project

    async with db_manager.session() as db:
        if req.resource_type == "kb":
            res = await db.execute(
                update(KnowledgeBase)
                .where(KnowledgeBase.id == req.resource_id)
                .values(classification=req.classification)
            )
        else:
            res = await db.execute(
                update(Project)
                .where(Project.id == req.resource_id)
                .values(classification=req.classification)
            )
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="资源不存在")
        await db.commit()
    _invalidate_authz_cache()
    return {
        "ok": True,
        "resource_type": req.resource_type,
        "resource_id": req.resource_id,
        "classification": req.classification,
    }


# ── 权限矩阵动态化管理 ──────────────────────────────────────────
def _effective_system_actions() -> dict[str, frozenset[str]]:
    """当前生效的系统动作矩阵 (已加载取表, 否则回退代码常量).

    供展示层 (/iam/meta, /me/permissions) 使用, 确保前端看到的动作列表
    与 system_action_allowed 的实际判定保持一致 (表化后管理员可动态增删动作).
    """
    from agentportcore.engine.infrastructure.authz.matrix_store import matrix_store

    if matrix_store.is_loaded():
        snap = matrix_store.snapshot()
        if snap is not None:
            return {k: frozenset(v) for k, v in snap["system_actions"].items()}
    return {k: frozenset(v) for k, v in SYSTEM_ACTION_ROLES.items()}


def _effective_default_resource_permissions() -> dict[str, frozenset[str]]:
    """当前生效的 default 资源角色权限 (已加载取表 default 行, 否则回退常量)."""
    from agentportcore.engine.infrastructure.authz.matrix_store import matrix_store

    if matrix_store.is_loaded():
        snap = matrix_store.snapshot()
        if snap is not None:
            out: dict[str, frozenset[str]] = {}
            for key, vals in snap["resource_role_actions"].items():
                rt, _, role = key.partition(":")
                if rt == "default":
                    out[role] = frozenset(vals)
            if out:
                return out
    return {k: frozenset(v) for k, v in RESOURCE_ROLE_PERMISSIONS["default"].items()}


def _matrix_snapshot(dim: str) -> MatrixSnapshotResponse:
    """构造某维度矩阵的当前生效快照 (已加载取表, 否则回退代码常量)."""
    from agentportcore.engine.infrastructure.authz.matrix_store import matrix_store

    snap = matrix_store.snapshot()
    if snap is not None:
        items = [MatrixEntry(key=k, values=v) for k, v in snap[dim].items()]
        return MatrixSnapshotResponse(loaded=True, source="table", items=items)

    if dim == "system_actions":
        from agentportcore.engine.domain.value_objects.roles import SYSTEM_ACTION_ROLES

        data = {k: sorted(v) for k, v in SYSTEM_ACTION_ROLES.items()}
    elif dim == "resource_role_actions":
        from agentportcore.engine.domain.value_objects.roles import RESOURCE_ROLE_PERMISSIONS

        data = {
            f"{rt}:{role}": sorted(v)
            for rt, matrix in RESOURCE_ROLE_PERMISSIONS.items()
            for role, v in matrix.items()
        }
    elif dim == "risk_gate":
        from agentportcore.engine.domain.value_objects.roles import (
            RISK_GATE_ELEVATED_ACTIONS,
            RISK_GATE_HIGH_ACTIONS,
        )

        data = {
            "elevated": sorted(RISK_GATE_ELEVATED_ACTIONS),
            "high": sorted(RISK_GATE_HIGH_ACTIONS),
        }
    elif dim == "classification_allowed_roles":
        from agentportcore.engine.domain.value_objects.roles import (
            CLASSIFICATION_RESTRICTED_ALLOWED_ROLES,
        )

        data = {"restricted": sorted(CLASSIFICATION_RESTRICTED_ALLOWED_ROLES)}
    else:  # classification_denied_actions
        from agentportcore.engine.domain.value_objects.roles import (
            CLASSIFICATION_CONFIDENTIAL_DENIED_ACTIONS,
        )

        data = {"confidential": sorted(CLASSIFICATION_CONFIDENTIAL_DENIED_ACTIONS)}
    items = [MatrixEntry(key=k, values=v) for k, v in data.items()]
    return MatrixSnapshotResponse(loaded=False, source="fallback", items=items)


async def _matrix_publish() -> None:
    """矩阵变更后: 刷新本实例内存 + 跨实例广播 + 清鉴权结果缓存."""
    from agentportcore.engine.infrastructure.authz.matrix_store import (
        broadcast_matrix_invalidation,
        matrix_store,
    )

    await matrix_store.refresh()
    await broadcast_matrix_invalidation()
    _invalidate_authz_cache()


@router.get("/matrix/system-actions", response_model=MatrixSnapshotResponse)
async def get_matrix_system_actions(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """查看矩阵2 (系统动作 → 允许角色), 展示当前生效配置."""
    return _matrix_snapshot("system_actions")


@router.put("/matrix/system-actions/{action}", response_model=MatrixSnapshotResponse)
async def update_matrix_system_action(
    action: str,
    req: MatrixValuesUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """全量替换某系统动作的允许角色集合 (写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzSystemActionRole

    async with db_manager.session() as db:
        await db.execute(delete(AuthzSystemActionRole).where(AuthzSystemActionRole.action == action))
        for role in req.values:
            db.add(AuthzSystemActionRole(action=action, role=role))
        await db.commit()
    logger.info(f"[iam] matrix system-action '{action}' updated to {req.values} by {user.uid}")
    await _matrix_publish()
    return _matrix_snapshot("system_actions")


@router.get("/matrix/resource-role-actions", response_model=MatrixSnapshotResponse)
async def get_matrix_resource_role_actions(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """查看矩阵4 (资源类型 × 角色 → 动作), 展示当前生效配置."""
    return _matrix_snapshot("resource_role_actions")


@router.put("/matrix/resource-role-actions/{resource_type}/{role}", response_model=MatrixSnapshotResponse)
async def update_matrix_resource_role_action(
    resource_type: str,
    role: str,
    req: MatrixValuesUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """全量替换某 (资源类型, 角色) 的动作集合 (写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzResourceRoleAction

    async with db_manager.session() as db:
        await db.execute(
            delete(AuthzResourceRoleAction).where(
                AuthzResourceRoleAction.resource_type == resource_type,
                AuthzResourceRoleAction.role == role,
            )
        )
        for action in req.values:
            db.add(AuthzResourceRoleAction(resource_type=resource_type, role=role, action=action))
        await db.commit()
    logger.info(
        f"[iam] matrix resource-role-action '{resource_type}:{role}' updated to {req.values} by {user.uid}"
    )
    await _matrix_publish()
    return _matrix_snapshot("resource_role_actions")


@router.get("/matrix/risk-gate", response_model=MatrixSnapshotResponse)
async def get_matrix_risk_gate(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """查看矩阵7 (风险等级 → 收紧动作集), 展示当前生效配置."""
    return _matrix_snapshot("risk_gate")


@router.put("/matrix/risk-gate/{risk_level}", response_model=MatrixSnapshotResponse)
async def update_matrix_risk_gate(
    risk_level: str,
    req: MatrixValuesUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """全量替换某风险等级的收紧动作集合 (写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzRiskGateRule

    async with db_manager.session() as db:
        await db.execute(
            delete(AuthzRiskGateRule).where(AuthzRiskGateRule.risk_level == risk_level)
        )
        for action in req.values:
            db.add(AuthzRiskGateRule(risk_level=risk_level, action=action))
        await db.commit()
    logger.info(f"[iam] matrix risk-gate '{risk_level}' updated to {req.values} by {user.uid}")
    await _matrix_publish()
    return _matrix_snapshot("risk_gate")


@router.get("/matrix/classification-allowed-roles", response_model=MatrixSnapshotResponse)
async def get_matrix_classification_allowed_roles(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """查看矩阵8a (密级 → 允许访问的角色集), 展示当前生效配置."""
    return _matrix_snapshot("classification_allowed_roles")


@router.put(
    "/matrix/classification-allowed-roles/{classification}", response_model=MatrixSnapshotResponse
)
async def update_matrix_classification_allowed_roles(
    classification: str,
    req: MatrixValuesUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """全量替换某密级允许访问的角色集合 (写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzClassificationAllowedRole

    async with db_manager.session() as db:
        await db.execute(
            delete(AuthzClassificationAllowedRole).where(
                AuthzClassificationAllowedRole.classification == classification
            )
        )
        for role in req.values:
            db.add(AuthzClassificationAllowedRole(classification=classification, role=role))
        await db.commit()
    logger.info(
        f"[iam] matrix classification-allowed-roles '{classification}' updated to {req.values} by {user.uid}"
    )
    await _matrix_publish()
    return _matrix_snapshot("classification_allowed_roles")


@router.get("/matrix/classification-denied-actions", response_model=MatrixSnapshotResponse)
async def get_matrix_classification_denied_actions(
    _: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """查看矩阵8b (密级 → 禁止的动作集), 展示当前生效配置."""
    return _matrix_snapshot("classification_denied_actions")


@router.put(
    "/matrix/classification-denied-actions/{classification}", response_model=MatrixSnapshotResponse
)
async def update_matrix_classification_denied_actions(
    classification: str,
    req: MatrixValuesUpdate,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """全量替换某密级禁止的动作集合 (写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzClassificationDeniedAction

    async with db_manager.session() as db:
        await db.execute(
            delete(AuthzClassificationDeniedAction).where(
                AuthzClassificationDeniedAction.classification == classification
            )
        )
        for action in req.values:
            db.add(AuthzClassificationDeniedAction(classification=classification, action=action))
        await db.commit()
    logger.info(
        f"[iam] matrix classification-denied-actions '{classification}' updated to {req.values} by {user.uid}"
    )
    await _matrix_publish()
    return _matrix_snapshot("classification_denied_actions")


@router.delete("/matrix/system-actions/{action}", response_model=MatrixSnapshotResponse)
async def delete_matrix_system_action(
    action: str,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """删除某系统动作的矩阵行 (键缺失视为无授权, 写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzSystemActionRole

    async with db_manager.session() as db:
        res = await db.execute(delete(AuthzSystemActionRole).where(AuthzSystemActionRole.action == action))
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"系统动作 '{action}' 不存在")
        await db.commit()
    logger.info(f"[iam] matrix system-action '{action}' deleted by {user.uid}")
    await _matrix_publish()
    return _matrix_snapshot("system_actions")


@router.delete(
    "/matrix/resource-role-actions/{resource_type}/{role}", response_model=MatrixSnapshotResponse
)
async def delete_matrix_resource_role_action(
    resource_type: str,
    role: str,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """删除某 (资源类型, 角色) 的矩阵行 (键缺失视为无授权, 写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzResourceRoleAction

    async with db_manager.session() as db:
        res = await db.execute(
            delete(AuthzResourceRoleAction).where(
                AuthzResourceRoleAction.resource_type == resource_type,
                AuthzResourceRoleAction.role == role,
            )
        )
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"资源角色动作 '{resource_type}:{role}' 不存在",
            )
        await db.commit()
    logger.info(f"[iam] matrix resource-role-action '{resource_type}:{role}' deleted by {user.uid}")
    await _matrix_publish()
    return _matrix_snapshot("resource_role_actions")


@router.delete("/matrix/risk-gate/{risk_level}", response_model=MatrixSnapshotResponse)
async def delete_matrix_risk_gate(
    risk_level: str,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """删除某风险等级的收紧动作矩阵行 (写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzRiskGateRule

    async with db_manager.session() as db:
        res = await db.execute(
            delete(AuthzRiskGateRule).where(AuthzRiskGateRule.risk_level == risk_level)
        )
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"风险等级 '{risk_level}' 不存在"
            )
        await db.commit()
    logger.info(f"[iam] matrix risk-gate '{risk_level}' deleted by {user.uid}")
    await _matrix_publish()
    return _matrix_snapshot("risk_gate")


@router.delete(
    "/matrix/classification-allowed-roles/{classification}", response_model=MatrixSnapshotResponse
)
async def delete_matrix_classification_allowed_roles(
    classification: str,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """删除某密级允许访问角色的矩阵行 (键缺失视为无授权 → 拒绝, 写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzClassificationAllowedRole

    async with db_manager.session() as db:
        res = await db.execute(
            delete(AuthzClassificationAllowedRole).where(
                AuthzClassificationAllowedRole.classification == classification
            )
        )
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"密级 '{classification}' 的允许角色行不存在",
            )
        await db.commit()
    logger.info(
        f"[iam] matrix classification-allowed-roles '{classification}' deleted by {user.uid}"
    )
    await _matrix_publish()
    return _matrix_snapshot("classification_allowed_roles")


@router.delete(
    "/matrix/classification-denied-actions/{classification}", response_model=MatrixSnapshotResponse
)
async def delete_matrix_classification_denied_actions(
    classification: str,
    user: AppUser = Depends(require_system_action("system:manage")),
) -> MatrixSnapshotResponse:
    """删除某密级禁止动作的矩阵行 (键缺失视为无禁止 → 放行, 写表后热生效)."""
    from sqlalchemy import delete

    from agentportcore.engine.infrastructure.postgres.database import db_manager
    from agentportcore.engine.infrastructure.postgres.models import AuthzClassificationDeniedAction

    async with db_manager.session() as db:
        res = await db.execute(
            delete(AuthzClassificationDeniedAction).where(
                AuthzClassificationDeniedAction.classification == classification
            )
        )
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"密级 '{classification}' 的禁止动作行不存在",
            )
        await db.commit()
    logger.info(
        f"[iam] matrix classification-denied-actions '{classification}' deleted by {user.uid}"
    )
    await _matrix_publish()
    return _matrix_snapshot("classification_denied_actions")


@router.post("/matrix/reload", response_model=dict[str, object])
async def reload_matrix(
    user: AppUser = Depends(require_system_action("system:manage")),
) -> dict[str, object]:
    """手动从 DB 重载矩阵缓存并跨实例广播 (迁移后 / 外部直改表后调用)."""
    await _matrix_publish()
    from agentportcore.engine.infrastructure.authz.matrix_store import matrix_store

    logger.info(f"[iam] matrix reloaded by {user.uid}")
    return {"ok": True, "loaded": matrix_store.is_loaded()}