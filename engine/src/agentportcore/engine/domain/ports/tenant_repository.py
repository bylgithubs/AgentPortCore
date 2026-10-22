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
