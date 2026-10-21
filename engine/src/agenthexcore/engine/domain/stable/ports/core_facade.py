from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class PermissionPort(Protocol):
    def check(self, subject: str, action: str, resource: str) -> bool: ...


@runtime_checkable
class QuotaPort(Protocol):
    async def check(self, agent_slug: str, cost: int = 1) -> bool: ...
    async def consume(self, agent_slug: str, cost: int = 1) -> None: ...
    async def check_multi_dimension(
        self,
        agent_slug: str,
        *,
        tokens: int = 0,
        calls: int = 1,
        duration_s: float = 0.0,
        concurrency: int = 1,
    ) -> dict[str, bool]: ...
    async def get_status(self, agent_slug: str) -> dict[str, Any]: ...


@runtime_checkable
class ConsistencyPort(Protocol):
    async def acquire_lease(self, resource: str, holder: str, ttl: float) -> bool: ...
    async def release_lease(self, resource: str, holder: str) -> None: ...


@runtime_checkable
class DataModelPort(Protocol):
    async def get(self, model: str, key: str) -> Any: ...
    async def save(self, model: str, key: str, data: Any) -> None: ...
    async def delete(self, model: str, key: str) -> bool: ...
    async def list(self, model: str, limit: int = 50) -> list[Any]: ...
    async def query(self, model: str, filter_expr: dict[str, Any] | None = None) -> list[Any]: ...


@runtime_checkable
class EngineServicePort(Protocol):
    async def route(self, engine_type: str, **kwargs: Any) -> Any: ...


@runtime_checkable
class CoreFacadePort(Protocol):
    """稳定核心域唯一对外Port组Facade — Layer 2 和 Layer 3 动态域调用稳定域的唯一入口。"""

    @property
    def permission(self) -> PermissionPort: ...

    @property
    def quota(self) -> QuotaPort: ...

    @property
    def consistency(self) -> ConsistencyPort: ...

    @property
    def data_model(self) -> DataModelPort: ...

    @property
    def engine_service(self) -> EngineServicePort: ...
