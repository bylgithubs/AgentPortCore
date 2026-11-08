from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(tags=["agent-config-instance"])


class CreateConfigInstanceRequest(BaseModel):
    manifest_slug: str = Field(..., min_length=1, description="AgentManifest slug")
    tenant_id: str = Field(..., min_length=1)
    owner_user_id: str = Field(..., min_length=1)
    config_overrides: dict[str, Any] = Field(default_factory=dict)
    share_scope: str = Field(default="private", description="private/department/tenant/public")
    share_allowed_users: list[str] = Field(default_factory=list)
    share_allowed_depts: list[str] = Field(default_factory=list)
    is_subagent: bool = False
    referenced_subagents: list[str] = Field(default_factory=list)


class UpdateConfigInstanceRequest(BaseModel):
    config_overrides: dict[str, Any] | None = None
    share_scope: str | None = None
    share_allowed_users: list[str] | None = None
    share_allowed_depts: list[str] | None = None
    expected_version: str | None = Field(
        default=None,
        description="乐观锁版本校验: 与 AgentConfigInstance.version 一致时才允许更新",
    )


class VisibleListRequest(BaseModel):
    tenant_id: str
    user_id: str
    department_id: str = ""


def _svc():
    from agentportcore.engine.application.deps import get_agent_config_service

    return get_agent_config_service()


@router.post("/agent-configs")
async def create_config_instance(req: CreateConfigInstanceRequest) -> dict[str, Any]:
    from agentportcore.engine.domain.entities.share import SharePolicy, ShareScope

    scope = ShareScope(req.share_scope)
    sp = SharePolicy(
        scope=scope,
        allowed_user_ids=list(req.share_allowed_users),
        allowed_department_ids=list(req.share_allowed_depts),
    )
    inst = await _svc().create_instance(
        manifest_slug=req.manifest_slug,
        tenant_id=req.tenant_id,
        owner_user_id=req.owner_user_id,
        config_overrides=req.config_overrides,
        share_policy=sp,
        is_subagent=req.is_subagent,
    )
    return {
        "instance_id": str(inst.instance_id),
        "manifest_slug": inst.manifest_slug,
        "version": inst.version,
    }


@router.get("/agent-configs/{instance_id}")
async def get_config_instance(instance_id: str) -> dict[str, Any]:
    inst = await _svc().get_instance(instance_id)
    if inst is None:
        raise HTTPException(status_code=404, detail="AgentConfigInstance not found")
    return {
        "instance_id": str(inst.instance_id),
        "manifest_slug": inst.manifest_slug,
        "tenant_id": inst.tenant_id,
        "owner_user_id": inst.owner_user_id,
        "config_overrides": inst.config_overrides,
        "version": inst.version,
        "share_scope": inst.share_policy.scope.value,
        "is_default": inst.is_default,
    }


@router.post("/agent-configs/list-visible")
async def list_visible(req: VisibleListRequest) -> list[dict[str, Any]]:
    from agentportcore.engine.domain.entities.share import ShareScope

    instances = await _svc().list_visible(req.tenant_id, req.user_id, req.department_id)

    instances = [i for i in instances if not getattr(i, "is_subagent", False)]

    def _sort_key(i) -> tuple:
        scope_priority = {
            ShareScope.PRIVATE.value: 0,
            ShareScope.DEPARTMENT.value: 1,
            ShareScope.TENANT.value: 2,
            ShareScope.PUBLIC.value: 3,
        }
        scope_val = getattr(getattr(i, "share_policy", None), "scope", None)
        scope_str = scope_val.value if hasattr(scope_val, "value") else str(scope_val) if scope_val else "private"
        return (
            0 if getattr(i, "is_default", False) else 1,
            0 if getattr(i, "owner_user_id", None) == req.user_id else 1,
            scope_priority.get(scope_str, 4),
        )

    instances.sort(key=_sort_key)

    results: list[dict[str, Any]] = []
    for i in instances:
        sp = getattr(i, "share_policy", None)
        scope_val = getattr(sp, "scope", None) if sp else None
        scope_str = scope_val.value if hasattr(scope_val, "value") else str(scope_val) if scope_val else "private"

        manifest_meta: dict[str, Any] = {}
        try:
            from agentportcore.engine.agents.registry import agent_registry

            manifest = getattr(agent_registry, "_manifests", {}).get(i.manifest_slug)
            if manifest is not None:
                manifest_meta["manifest_name"] = getattr(manifest, "name", i.manifest_slug)
                manifest_meta["description"] = getattr(i, "description", None) or getattr(manifest, "description", None)
                manifest_meta["capabilities"] = list(getattr(manifest, "capabilities", ()))
                manifest_meta["supported_plan_levels"] = list(getattr(manifest, "supported_plan_levels", ("direct",)))
                manifest_meta["can_orchestrate"] = getattr(manifest, "can_orchestrate", False)
                manifest_meta["is_subagent_capable"] = getattr(manifest, "is_subagent_capable", True)
                manifest_meta["exposes_as_tool"] = getattr(manifest, "exposes_as_tool", False)
        except Exception:
            pass

        results.append(
            {
                "instance_id": str(i.instance_id),
                "manifest_slug": i.manifest_slug,
                "version": i.version,
                "description": manifest_meta.pop("description", getattr(i, "description", None)),
                "icon_url": getattr(i, "icon_url", None),
                "is_default": getattr(i, "is_default", False),
                "is_owner": getattr(i, "owner_user_id", None) == req.user_id,
                "share_scope": scope_str,
                "is_subagent": getattr(i, "is_subagent", False),
                "manifest_name": manifest_meta.pop("manifest_name", i.manifest_slug),
                **manifest_meta,
            }
        )
    return results


@router.put("/agent-configs/{instance_id}")
async def update_config_instance(instance_id: str, req: UpdateConfigInstanceRequest) -> dict[str, Any]:
    from agentportcore.engine.domain.entities.share import SharePolicy, ShareScope
    from agentportcore.engine.domain.ports.agent_config_instance import AgentConfigVersionConflictError

    sp: SharePolicy | None = None
    if req.share_scope is not None:
        current = await _svc().get_instance(instance_id)
        if current is None:
            raise HTTPException(status_code=404, detail="AgentConfigInstance not found")
        existing = current.share_policy
        scope = ShareScope(req.share_scope)
        users = req.share_allowed_users if req.share_allowed_users is not None else existing.allowed_user_ids
        depts = req.share_allowed_depts if req.share_allowed_depts is not None else existing.allowed_department_ids
        sp = SharePolicy(scope=scope, allowed_user_ids=users, allowed_department_ids=depts)

    try:
        updated = await _svc().update_instance(
            instance_id,
            config_overrides=req.config_overrides,
            share_policy=sp,
            expected_version=req.expected_version,
        )
    except AgentConfigVersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"instance_id": str(updated.instance_id), "version": updated.version}


@router.delete("/agent-configs/{instance_id}")
async def delete_config_instance(instance_id: str) -> dict[str, Any]:
    ok = await _svc().delete_instance(instance_id)
    if not ok:
        raise HTTPException(status_code=404, detail="AgentConfigInstance not found")
    return {"deleted": True}


@router.put("/agent-configs/{instance_id}/set-default")
async def set_default_instance(tenant_id: str, instance_id: str) -> dict[str, Any]:
    await _svc().set_default_instance(tenant_id, instance_id)
    return {"tenant_id": tenant_id, "default_instance_id": instance_id}


@router.post("/agent-configs/{instance_id}/resolve-context")
async def resolve_context(instance_id: str) -> dict[str, Any]:
    ctx = await _svc().resolve_context(instance_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="AgentConfigInstance not found")
    return ctx.to_dict()