from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class MessageRepositoryPort(Protocol):
    async def list_by_thread(self, thread_id: str) -> list[dict]: ...
    async def create(
        self,
        *,
        thread_id: str,
        role: str,
        content: str,
        content_blocks: list[dict] | None = None,
        extra_metadata: dict | None = None,
    ) -> dict: ...
    async def delete(self, message_id: int) -> bool: ...
    async def delete_from(self, thread_id: str, message_id: int) -> int: ...


@runtime_checkable
class ConversationRepositoryPort(Protocol):
    async def create(self, *, thread_id: str, uid: str, project_id: int, title: str | None = None) -> None: ...
    async def get(self, thread_id: str) -> dict | None: ...
    async def update_title(self, thread_id: str, title: str) -> bool: ...
    async def update_pinned(self, thread_id: str, pinned: bool) -> bool: ...