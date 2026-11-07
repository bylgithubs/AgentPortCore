from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OCRResult:
    text: str
    confidence: float = 0.0
    blocks: list[dict] | None = None


class OCRTool:
    """OCR 工具，复用 engine 的 DefaultMultimodalProvider。"""

    def __init__(self, provider: str = "default") -> None:
        self._provider = provider

    async def execute(self, image_url: str, language: str = "chi_sim+eng") -> OCRResult:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        text = await get_multimodal_provider().ocr(image_url)
        return OCRResult(text=text, confidence=1.0 if text else 0.0, blocks=None)
