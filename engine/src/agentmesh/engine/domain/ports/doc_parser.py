from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class DocParserPort(Protocol):
    async def parse(self, file_path: str) -> str: ...

    @property
    def supported_extensions(self) -> list[str]: ...
