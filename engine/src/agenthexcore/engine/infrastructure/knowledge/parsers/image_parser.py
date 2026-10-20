from __future__ import annotations

from pathlib import Path

from agenthexcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser


class ImageParser(BaseDocParser):
    SUPPORTED_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

    @property
    def supported_extensions(self) -> list[str]:
        return sorted(self.SUPPORTED_EXT)

    async def parse(self, file_path: str) -> str:
        path = Path(file_path)
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore

            img = Image.open(str(path))
            text = pytesseract.image_to_string(img, lang="eng+chi_sim")
            return text.strip()
        except ImportError:
            return f"[image:{path.name} OCR unavailable - install pytesseract & pillow]"
        except Exception as exc:
            return f"[image:{path.name} OCR failed: {exc}]"
