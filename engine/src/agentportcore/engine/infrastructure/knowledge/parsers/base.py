from __future__ import annotations

from abc import ABC, abstractmethod


class BaseDocParser(ABC):
    @property
    @abstractmethod
    def supported_extensions(self) -> list[str]: ...

    @abstractmethod
    async def parse(self, file_path: str) -> str: ...
