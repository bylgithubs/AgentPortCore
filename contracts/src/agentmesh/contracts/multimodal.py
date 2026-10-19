from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, runtime_checkable


class ContentBlockType(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    TOOL_USE = "tool_use"
    TOOL_RESULT = "tool_result"


@dataclass
class ContentBlock:
    type: ContentBlockType
    content: str = ""
    url: str | None = None
    mime_type: str | None = None
    metadata: dict = field(default_factory=dict)


@runtime_checkable
class MultimodalPort(Protocol):
    async def ocr(self, image_url: str) -> str: ...

    async def vision_analyze(self, image_url: str, prompt: str) -> str: ...

    async def generate_image(self, prompt: str, size: str = "1024x1024") -> str: ...

    async def transcribe(self, audio_url: str) -> str: ...
