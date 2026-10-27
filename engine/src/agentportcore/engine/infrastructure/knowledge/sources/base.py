from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class SourceFetchResult:
    content: bytes | None = None
    text: str = ""
    source_url: str = ""
    content_type: str = ""
    file_name: str = ""
    file_ext: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    status: str = "ok"


class KnowledgeSource(ABC):
    kind: str = "base"

    @abstractmethod
    async def fetch(self, uri: str, **kwargs: Any) -> SourceFetchResult: ...

    async def validate(self, uri: str) -> tuple[bool, str]:
        return True, ""
