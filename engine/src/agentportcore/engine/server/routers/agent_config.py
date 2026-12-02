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
    is_subagent: bool = False
    referenced_subagents: list[str] = Field(default_factory=list)


class UpdateConfigInstanceRequest(BaseModel):
    config_overrides: dict[str, Any] | None = None
    expected_version: str | None = Field(
        default=None,
        description="乐观锁版本校验: 与 AgentConfigInstance.version 一致时才允许更新",
    )


class VisibleListRequest(BaseModel):
    tenant_id: str
    user_id: str
    group_ids: list[str] = Field(default_factory=list, description="用户所属组 ID 列表 (SCIM 同步自 group_members)")


class ShareRequest(BaseModel):
    subject_type: str = Field("user", description="user/group/tenant")
    subject_id: str = Field(..., min_length=1)
    role: str = Field("viewer", description="owner/editor/viewer")


def _svc():
    from agentportcore.engine.application.deps import get_agent_config_service

    return get_agent_config_service()


@router.post("/agent-configs")
async def create_config_instance(req: CreateConfigInstanceRequest) -> dict[str, Any]:
    from agentportcore.engine.domain.stable.services.quota_enforcer import QuotaExceededError

    try:
        inst = await _svc().create_instance(
            manifest_slug=req.manifest_slug,
            tenant_id=req.tenant_id,
            owner_user_id=req.owner_user_id,
            config_overrides=req.config_overrides,
            is_subagent=req.is_subagent,
        )
    except QuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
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
        "is_default": inst.is_default,
    }


@router.post("/agent-configs/list-visible")
async def list_visible(req: VisibleListRequest) -> list[dict[str, Any]]:
    instances = await _svc().list_visible(req.tenant_id, req.user_id, req.group_ids)

    instances = [i for i in instances if not getattr(i, "is_subagent", False)]

    results: list[dict[str, Any]] = []
    for i in instances:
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
                "is_subagent": getattr(i, "is_subagent", False),
                "manifest_name": manifest_meta.pop("manifest_name", i.manifest_slug),
                **manifest_meta,
            }
        )
    return results


@router.put("/agent-configs/{instance_id}")
async def update_config_instance(instance_id: str, req: UpdateConfigInstanceRequest) -> dict[str, Any]:
    from agentportcore.engine.domain.ports.agent_config_instance import AgentConfigVersionConflictError

    try:
        updated = await _svc().update_instance(
            instance_id,
            config_overrides=req.config_overrides,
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


@router.post("/agent-configs/{instance_id}/share")
async def share_instance(instance_id: str, req: ShareRequest) -> dict[str, Any]:
    """通过统一权限模型授权 agent_instance 访问."""
    inst = await _svc().get_instance(instance_id)
    if inst is None:
        raise HTTPException(status_code=404, detail="AgentConfigInstance not found")
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    await get_permission_adapter().grant(
        resource_type="agent_instance",
        resource_id=instance_id,
        subject_type=req.subject_type,
        subject_id=req.subject_id,
        role=req.role,
        tenant_id=inst.tenant_id,
    )
    return {"shared": True, "instance_id": instance_id}


@router.delete("/agent-configs/{instance_id}/share/{subject_type}/{subject_id}")
async def unshare_instance(instance_id: str, subject_type: str, subject_id: str) -> dict[str, Any]:
    from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

    await get_permission_adapter().revoke("agent_instance", instance_id, subject_type, subject_id)
    return {"unshared": True, "instance_id": instance_id}


@router.post("/agent-configs/{instance_id}/resolve-context")
async def resolve_context(instance_id: str) -> dict[str, Any]:
    ctx = await _svc().resolve_context(instance_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="AgentConfigInstance not found")
    return ctx.to_dict()
