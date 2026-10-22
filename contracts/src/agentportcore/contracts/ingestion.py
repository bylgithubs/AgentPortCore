from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class IngestionPort(Protocol):
    async def ingest_file(self, kb_id: str, file_path: str, metadata: dict | None = None) -> str: ...

    async def ingest_text(self, kb_id: str, content: str, metadata: dict | None = None) -> str: ...

    async def list_documents(self, kb_id: str) -> list[dict]: ...

    async def delete_document(self, doc_id: str) -> bool: ...
