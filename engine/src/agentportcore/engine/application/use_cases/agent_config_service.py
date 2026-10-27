from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.agent import AgentManifest
    from agentportcore.engine.domain.entities.context import BaseContext
    from agentportcore.engine.domain.entities.share import SharePolicy


class AgentConfigService:
    """融合方案的配置实例管理 Use Case.

    职责:
    - 创建/检索/更新 AgentConfigInstance (骨架 + config + 权限 → 实例)
    - 合并 manifest.default_config + instance.config_overrides → 最终 Context
    - 列表按 SharePolicy 过滤（ACL 原生协作）
    - 实例版本 bump
    """

    def __init__(
        self,
        *,
        instance_port: Any,
        manifest_port: Any | None = None,
        context_registry: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._instance_port = instance_port
        self._manifest_port = manifest_port
        self._context_registry = context_registry
        self._logger = logger or logging.getLogger(__name__)

    async def create_instance(
        self,
        *,
        manifest_slug: str,
        tenant_id: str,
        owner_user_id: str,
        config_overrides: dict[str, Any] | None = None,
        share_policy: SharePolicy | None = None,
        is_subagent: bool = False,
    ) -> Any:
        return await self._instance_port.create(
            manifest_slug=manifest_slug,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            config_overrides=config_overrides or {},
            share_policy=share_policy,
            is_subagent=is_subagent,
        )

    async def get_instance(self, instance_id: str) -> Any:
        return await self._instance_port.get(instance_id)

    async def list_visible(
        self,
        tenant_id: str,
        user_id: str,
        department_id: str,
    ) -> list[Any]:
        return await self._instance_port.list_visible(tenant_id, user_id, department_id)

    async def update_instance(
        self,
        instance_id: str,
        config_overrides: dict[str, Any] | None = None,
        share_policy: Any | None = None,
        expected_version: str | None = None,
    ) -> Any:
        return await self._instance_port.update_config(
            str(instance_id),
            config_overrides,
            share_policy,
            expected_version,
        )

    async def delete_instance(self, instance_id: str) -> bool:
        return await self._instance_port.delete(str(instance_id))

    async def set_default_instance(self, tenant_id: str, instance_id: str | None) -> None:
        await self._instance_port.set_default(tenant_id, str(instance_id) if instance_id else None)

    async def resolve_context(
        self,
        instance_id: str,
    ) -> BaseContext | None:
        instance = await self._instance_port.get(instance_id)
        if instance is None:
            return None
        manifest: AgentManifest | None = None
        if self._manifest_port:
            manifest = await self._manifest_port.get(instance.manifest_slug) if hasattr(
                self._manifest_port, "get"
            ) else None
        if manifest is None:
            from agentportcore.engine.domain.entities.agent import AgentManifest
            manifest = AgentManifest(slug=instance.manifest_slug, name=instance.manifest_slug)

        registry = self._context_registry.list_all() if self._context_registry else None
        return instance.resolve_context(manifest, registry)
