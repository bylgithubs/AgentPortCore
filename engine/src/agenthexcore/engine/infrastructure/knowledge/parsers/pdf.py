from __future__ import annotations

from agenthexcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser
from loguru import logger

from agenthexcore.engine.infrastructure.observability.otel_tracer import traced


class PdfParser(BaseDocParser):
    @property
    def supported_extensions(self) -> list[str]:
        return [".pdf"]

    @traced("parser.pdf", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        try:
            import pypdfium2 as pdfium

            pdf = pdfium.PdfDocument(file_path)
            pages_text: list[str] = []
            for i in range(len(pdf)):
                page = pdf[i]
                textpage = page.get_textpage()
                pages_text.append(textpage.get_text_range())
                textpage.close()
            pdf.close()
            return "\n\n".join(pages_text)
        except ImportError:
            logger.warning("pypdfium2 not installed; fallback to plain text extraction")
            return await _fallback_pdf_text(file_path)
        except Exception as exc:
            logger.error(f"PDF parse failed {file_path}: {exc}")
            return ""


async def _fallback_pdf_text(file_path: str) -> str:
    import re

    import aiofiles

    async with aiofiles.open(file_path, mode="rb") as f:
        raw = await f.read()
    text_bytes = re.findall(rb"[\x20-\x7e]{4,}", raw)
    return "\n".join(b.decode("ascii", errors="ignore") for b in text_bytes)
