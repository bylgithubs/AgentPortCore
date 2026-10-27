from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.context import BaseContext


@runtime_checkable
class ContextRegistryPort(Protocol):
    """BaseContext 子类的动态注册端口."""

    def register(self, slug: str, context_cls: type[BaseContext]) -> None: ...

    def get(self, slug: str) -> type[BaseContext] | None: ...

    def list_all(self) -> dict[str, type[BaseContext]]: ...
