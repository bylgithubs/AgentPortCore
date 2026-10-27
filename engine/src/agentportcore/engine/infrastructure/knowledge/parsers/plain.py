from __future__ import annotations

from agentportcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser
from agentportcore.engine.infrastructure.observability.otel_tracer import traced


class PlainTextParser(BaseDocParser):
    @property
    def supported_extensions(self) -> list[str]:
        return [
            ".txt",
            ".md",
            ".markdown",
            ".csv",
            ".json",
            ".yaml",
            ".yml",
            ".py",
            ".js",
            ".ts",
            ".go",
            ".java",
            ".sql",
            ".html",
            ".htm",
            ".xml",
            ".log",
        ]

    @traced("parser.plain", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        import aiofiles

        async with aiofiles.open(file_path, encoding="utf-8", errors="ignore") as f:
            return await f.read()
