from __future__ import annotations

from pathlib import Path

from agentportcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser
from agentportcore.engine.infrastructure.observability.otel_tracer import traced


class ImageParser(BaseDocParser):
    SUPPORTED_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif", ".heic"}

    @property
    def supported_extensions(self) -> list[str]:
        return sorted(self.SUPPORTED_EXT)

    @traced("parser.image", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        path = Path(file_path)
        if not path.exists():
            return f"[image:{path.name} file not found]"

        result = await self._rapidocr_parse(path)
        if result is not None:
            return result

        result = await self._mineru_api_parse(path)
        if result is not None:
            return result

        result = await self._pytesseract_parse(path)
        if result is not None:
            return result

        return f"[image:{path.name} OCR unavailable - install rapidocr, pytesseract, or configure MINERU_API_URL]"

    @staticmethod
    async def _rapidocr_parse(path: Path) -> str | None:
        try:
            from rapidocr import RapidOCR  # type: ignore

            ocr = RapidOCR()
            result, _ = ocr(str(path))
            if not result:
                return ""
            lines: list[str] = []
            for item in result:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    text = item[1]
                    if text:
                        lines.append(str(text))
            return "\n".join(lines).strip()
        except ImportError:
            return None
        except Exception as exc:
            return f"[rapidocr:{path.name} failed: {exc}]"

    @staticmethod
    async def _mineru_api_parse(path: Path) -> str | None:
        import os

        mineru_url = os.environ.get("MINERU_API_URL") or os.environ.get("OCR_ENDPOINT")
        if not mineru_url:
            return None
        try:
            import base64

            import httpx

            data = path.read_bytes()
            b64 = base64.b64encode(data).decode("utf-8")
            mime = _guess_mime(path)
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(
                    f"{mineru_url.rstrip('/')}/ocr",
                    json={"file_data": b64, "mime_type": mime},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    return (
                        payload.get("text", "")
                        or payload.get("result", {}).get("text", "")
                        or str(payload)
                    ).strip()
        except Exception:
            return None
        return None

    @staticmethod
    async def _pytesseract_parse(path: Path) -> str | None:
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore

            img = Image.open(str(path))
            text = pytesseract.image_to_string(img, lang="eng+chi_sim")
            return text.strip()
        except ImportError:
            return None
        except Exception as exc:
            return f"[pytesseract:{path.name} failed: {exc}]"


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".heic": "image/heic",
    }.get(ext, "image/png")
