from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.context import BaseContext


@runtime_checkable
class ContextRegistryPort(Protocol):
    """BaseContext 子类的动态注册端口.

    扩展热插拔 API (比最小 Port 多):
      unregister / clear / auto_discover / reload / slug_for
    """

    def register(self, slug: str, context_cls: type[BaseContext]) -> None: ...

    def unregister(self, slug: str) -> type[BaseContext] | None: ...

    def clear(self) -> None: ...

    def get(self, slug: str) -> type[BaseContext] | None: ...

    def list_all(self) -> dict[str, type[BaseContext]]: ...

    def slug_for(self, context_cls: type[BaseContext]) -> str | None: ...

    def auto_discover(self) -> list[str]: ...

    def reload(self) -> list[str]: ...
