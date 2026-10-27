from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from agentportcore.engine.domain.entities.agent import AgentConfigInstance
from agentportcore.engine.domain.entities.share import SharePolicy, ShareScope
from agentportcore.engine.domain.ports.agent_config_instance import (
    AgentConfigInstancePort,
    AgentConfigVersionConflictError,
)


class InMemoryAgentConfigInstanceRepo:
    """AgentConfigInstance 的内存实现 — 用于开发/测试/单机模式."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._store: dict[str, AgentConfigInstance] = {}
        self._logger = logger or logging.getLogger(__name__)
        self._default_map: dict[str, str] = {}

    def _visible_filter(
        self,
        tenant_id: str,
        user_id: str,
        department_id: str,
    ) -> list[AgentConfigInstance]:
        return [
            inst
            for inst in self._store.values()
            if inst.tenant_id == tenant_id
            and inst.check_visible(user_id, department_id, tenant_id)
        ]

    async def create(
        self,
        *,
        manifest_slug: str,
        tenant_id: str,
        owner_user_id: str,
        config_overrides: dict[str, Any],
        share_policy: SharePolicy | None = None,
        is_subagent: bool = False,
        referenced_subagents: list[str] | None = None,
    ) -> AgentConfigInstance:
        instance = AgentConfigInstance(
            manifest_slug=manifest_slug,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
            config_overrides=config_overrides,
            share_policy=share_policy or SharePolicy(),
            is_subagent=is_subagent,
            referenced_subagents=referenced_subagents or [],
        )
        self._store[str(instance.instance_id)] = instance
        self._logger.info(
            "AgentConfigInstance created: %s (manifest=%s, owner=%s)",
            instance.instance_id, manifest_slug, owner_user_id,
        )
        return instance

    async def get(self, instance_id: str) -> AgentConfigInstance | None:
        return self._store.get(str(instance_id))

    async def get_by_owner(self, owner_user_id: str) -> list[AgentConfigInstance]:
        return [inst for inst in self._store.values() if inst.owner_user_id == owner_user_id]

    async def list_visible(
        self,
        tenant_id: str,
        user_id: str,
        department_id: str,
    ) -> list[AgentConfigInstance]:
        return self._visible_filter(tenant_id, user_id, department_id)

    async def update_config(
        self,
        instance_id: str,
        config_overrides: dict[str, Any] | None = None,
        share_policy: SharePolicy | None = None,
        expected_version: str | None = None,
    ) -> AgentConfigInstance:
        inst = self._store.get(str(instance_id))
        if inst is None:
            raise KeyError(f"AgentConfigInstance {instance_id} not found")
        if expected_version is not None and inst.version != expected_version:
            raise AgentConfigVersionConflictError(
                f"AgentConfigInstance {instance_id}: expected version {expected_version}, "
                f"actual {inst.version}"
            )
        if config_overrides is not None:
            inst.config_overrides.update(config_overrides)
        if share_policy is not None:
            inst.share_policy = share_policy
        inst.bump_version()
        self._store[str(instance_id)] = inst
        return inst

    async def delete(self, instance_id: str) -> bool:
        return self._store.pop(str(instance_id), None) is not None

    async def set_default(self, tenant_id: str, instance_id: str | None) -> None:
        for inst in self._store.values():
            if inst.tenant_id == tenant_id:
                inst.is_default = (str(inst.instance_id) == instance_id) if instance_id else False

    async def find_by_manifest(self, manifest_slug: str) -> list[AgentConfigInstance]:
        return [inst for inst in self._store.values() if inst.manifest_slug == manifest_slug]
