from __future__ import annotations

import enum
from typing import Any

from agentportcore.engine.infrastructure.knowledge.sources.base import KnowledgeSource
from loguru import logger


class SourceKind(str, enum.Enum):
    URL = "url"
    WEBHOOK = "webhook"
    NOTION = "notion"
    DIRECT_UPLOAD = "direct_upload"
    DATABASE = "database"


class KnowledgeSourceRegistry:
    _instance: KnowledgeSourceRegistry | None = None

    def __init__(self) -> None:
        self._sources: dict[str, KnowledgeSource] = {}
        self._register_builtins()

    @classmethod
    def instance(cls) -> KnowledgeSourceRegistry:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _register_builtins(self) -> None:
        from agentportcore.engine.infrastructure.knowledge.sources.connectors import (
            DatabaseKnowledgeSource,
            NotionKnowledgeSource,
            WebhookKnowledgeSource,
        )
        from agentportcore.engine.infrastructure.knowledge.sources.url_source import UrlKnowledgeSource

        self.register(UrlKnowledgeSource())
        self.register(NotionKnowledgeSource())
        self.register(WebhookKnowledgeSource())
        self.register(DatabaseKnowledgeSource())

    def register(self, source: KnowledgeSource) -> None:
        self._sources[source.kind] = source
        logger.debug(f"KnowledgeSourceRegistry: registered '{source.kind}'")

    def get(self, kind: str) -> KnowledgeSource | None:
        return self._sources.get(kind)

    async def fetch(self, kind: str, uri: str, **kwargs: Any):
        source = self.get(kind)
        if not source:
            from agentportcore.engine.infrastructure.knowledge.sources.base import SourceFetchResult

            return SourceFetchResult(error=f"Unknown source kind: {kind}", status="failed")
        return await source.fetch(uri, **kwargs)

    def list_kinds(self) -> list[str]:
        return sorted(self._sources.keys())

    def __contains__(self, kind: str) -> bool:
        return kind in self._sources
