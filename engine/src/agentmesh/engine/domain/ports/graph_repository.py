from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class GraphRepositoryPort(Protocol):
    async def save_entities(
        self, uid: str, entities: list[dict[str, Any]]
    ) -> list[str]: ...

    async def save_relations(
        self, uid: str, relations: list[dict[str, Any]]
    ) -> None: ...

    async def find_entities(
        self, uid: str, keyword: str, limit: int = 20
    ) -> list[dict[str, Any]]: ...

    async def traverse(
        self,
        uid: str,
        start_name: str | None = None,
        start_id: str | None = None,
        max_depth: int = 2,
    ) -> dict[str, Any]: ...

    async def delete_by_uid(self, uid: str) -> None: ...