from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.agent import AgentConfigInstance
    from agentportcore.engine.domain.entities.share import SharePolicy


class AgentConfigVersionConflictError(Exception):
    """乐观锁冲突: 传入的 expected_version 与实际 version 不匹配."""


@runtime_checkable
class AgentConfigInstancePort(Protocol):
    """Agent 配置实例的持久化端口 — 融合方案核心新增."""

    async def create(
        self,
        *,
        manifest_slug: str,
        tenant_id: str,
        owner_user_id: str,
        config_overrides: dict,
        share_policy: SharePolicy | None = None,
        is_subagent: bool = False,
        referenced_subagents: list[str] | None = None,
    ) -> AgentConfigInstance: ...

    async def get(self, instance_id: str) -> AgentConfigInstance | None: ...

    async def get_by_owner(self, owner_user_id: str) -> list[AgentConfigInstance]: ...

    async def list_visible(
        self,
        tenant_id: str,
        user_id: str,
        department_id: str,
    ) -> list[AgentConfigInstance]: ...

    async def update_config(
        self,
        instance_id: str,
        config_overrides: dict | None = None,
        share_policy: SharePolicy | None = None,
        expected_version: str | None = None,
    ) -> AgentConfigInstance: ...

    async def delete(self, instance_id: str) -> bool: ...

    async def set_default(self, tenant_id: str, instance_id: str | None) -> None: ...

    async def find_by_manifest(self, manifest_slug: str) -> list[AgentConfigInstance]: ...
