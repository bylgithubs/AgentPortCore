from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.tenant import Tenant


class TenantRepositoryPort(ABC):
    @abstractmethod
    async def get_by_id(self, tenant_id: str) -> Tenant | None: ...

    @abstractmethod
    async def get_by_api_key(self, api_key_hash: str) -> Tenant | None: ...

    @abstractmethod
    async def save(self, tenant: Tenant) -> None: ...

    @abstractmethod
    async def increment_usage(
        self,
        tenant_id: str,
        runs: int = 0,
        tokens: int = 0,
        llm_calls: int = 0,
    ) -> None: ...

    @abstractmethod
    async def rotate_api_key(self, tenant_id: str) -> str:
        """7.10 生成新 api_key 写入 secondary 槽 (双 key 过渡期), 返回明文新 key (仅此一次)."""
        ...

    @abstractmethod
    async def promote_api_key(self, tenant_id: str) -> None:
        """7.10 secondary 提升为 primary 并清空 secondary, 旧 key 立即失效."""
        ...
