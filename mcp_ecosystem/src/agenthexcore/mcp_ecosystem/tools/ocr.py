from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OCRResult:
    text: str
    confidence: float = 0.0
    blocks: list[dict] | None = None


class OCRTool:
    def __init__(self, provider: str = "rapidocr") -> None:
        self._provider = provider

    async def execute(self, image_url: str, language: str = "chi_sim+eng") -> OCRResult:
        text = f"[OCR skeleton] provider={self._provider} image={image_url} lang={language}"
        return OCRResult(text=text, confidence=0.0, blocks=None)
