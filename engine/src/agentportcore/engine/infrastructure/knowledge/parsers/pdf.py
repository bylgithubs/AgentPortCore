from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.infrastructure.knowledge.parsers.base import BaseDocParser
from agentportcore.engine.infrastructure.observability.otel_tracer import traced
from loguru import logger


@dataclass
class PdfBlock:
    block_type: str = "text"
    content: str = ""
    page: int = 0
    heading_level: int | None = None
    table_html: str | None = None
    caption: str | None = None


@dataclass
class StructuredPdfContent:
    raw_text: str = ""
    blocks: list[PdfBlock] = field(default_factory=list)
    pages: int = 0
    tables_found: int = 0
    images_found: int = 0
    ocr_applied: bool = False
    deep_mode: bool = False

    def plain_text(self) -> str:
        parts: list[str] = []
        for b in self.blocks:
            if b.block_type == "heading":
                prefix = "#" * (b.heading_level or 1) + " "
                parts.append(f"\n{prefix}{b.content}\n")
            elif b.block_type == "paragraph":
                parts.append(f"{b.content}\n\n")
            elif b.block_type == "table":
                caption = f"[Table: {b.caption}]\n" if b.caption else ""
                parts.append(f"\n{caption}{b.content}\n\n")
            elif b.block_type == "image":
                caption = f"[Image: {b.caption}]\n" if b.caption else ""
                parts.append(f"\n{caption}")
            elif b.block_type == "code":
                parts.append(f"\n```\n{b.content}\n```\n")
            else:
                parts.append(f"{b.content}\n")
        return "\n".join(parts).strip() or self.raw_text


class PdfParser(BaseDocParser):
    @property
    def supported_extensions(self) -> list[str]:
        return [".pdf"]

    @traced("parser.pdf", attr_keys=("file_path",))
    async def parse(self, file_path: str) -> str:
        structured = await self.parse_structured(file_path)
        return structured.plain_text()

    @traced("parser.pdf.structured", attr_keys=("file_path",))
    async def parse_structured(self, file_path: str) -> StructuredPdfContent:
        result = StructuredPdfContent()

        try:
            import pypdfium2 as pdfium

            pdf = pdfium.PdfDocument(file_path)
            result.pages = len(pdf)

            settings = _get_settings_safe()
            enable_deep = settings.get("knowledge_pdf_deep_parse", False)
            enable_ocr_fallback = settings.get("multimodal_ocr_mineru_url") is not None

            for page_idx in range(len(pdf)):
                page = pdf[page_idx]
                page_textpage = page.get_textpage()
                page_text = page_textpage.get_text_range()
                page_textpage.close()

                if page_text.strip():
                    paragraphs = _split_into_paragraphs(page_text)
                    for para in paragraphs:
                        if para.strip():
                            heading_level = _detect_heading(para)
                            if heading_level is not None:
                                result.blocks.append(
                                    PdfBlock(
                                        block_type="heading",
                                        content=para.strip(),
                                        page=page_idx + 1,
                                        heading_level=heading_level,
                                    )
                                )
                            else:
                                result.blocks.append(
                                    PdfBlock(
                                        block_type="paragraph",
                                        content=para.strip(),
                                        page=page_idx + 1,
                                    )
                                )
                else:
                    if enable_ocr_fallback:
                        ocr_text = await _ocr_page(file_path, page_idx)
                        if ocr_text and ocr_text.strip():
                            result.blocks.append(
                                PdfBlock(
                                    block_type="paragraph",
                                    content=ocr_text.strip(),
                                    page=page_idx + 1,
                                )
                            )
                            result.ocr_applied = True

                if enable_deep:
                    try:
                        tables = await _extract_tables_from_page(page, file_path, page_idx)
                        for tbl in tables:
                            result.blocks.append(tbl)
                            result.tables_found += 1

                        images = await _extract_images_from_page(page, file_path, page_idx)
                        for img in images:
                            result.blocks.append(img)
                            result.images_found += 1
                    except Exception as exc:
                        logger.debug(f"deep parse page {page_idx + 1} failed: {exc}")

                page.close()

            pdf.close()
            result.deep_mode = enable_deep
            result.raw_text = "\n\n".join(b.content for b in result.blocks)

        except ImportError:
            logger.warning("pypdfium2 not installed; fallback to MinerU or plain text extraction")
            fallback_result = await _fallback_pdf_deep(file_path)
            if fallback_result.blocks:
                return fallback_result
            result.raw_text = await _fallback_pdf_text(file_path)
            result.blocks = [
                PdfBlock(block_type="paragraph", content=para.strip(), page=1)
                for para in result.raw_text.split("\n\n")
                if para.strip()
            ]

        except Exception as exc:
            logger.error(f"PDF parse failed {file_path}: {exc}")
            result.raw_text = ""

        return result


def _get_settings_safe() -> dict[str, Any]:
    try:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        return {
            "knowledge_pdf_deep_parse": getattr(s, "knowledge_pdf_deep_parse", False),
            "multimodal_ocr_mineru_url": getattr(s, "multimodal_ocr_mineru_url", None),
            "multimodal_ocr_paddlex_url": getattr(s, "multimodal_ocr_paddlex_url", None),
        }
    except Exception:
        return {}


def _split_into_paragraphs(text: str) -> list[str]:
    if not text:
        return []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return [p.strip() for p in normalized.split("\n\n") if p.strip()]


def _detect_heading(text: str) -> int | None:
    stripped = text.strip()
    if not stripped or len(stripped) > 100:
        return None

    ends_with_punct = stripped.endswith((".", "!", "?", "。", "！", "？"))
    if ends_with_punct:
        return None

    all_caps = stripped.isupper() and len(stripped) >= 3
    short_upper = len(stripped) <= 60 and all_caps
    numbered = any(stripped.startswith(f"{i}. ") for i in range(1, 10))
    roman = any(stripped.startswith(p) for p in ["I.", "II.", "III.", "IV.", "V.", "VI.", "VII.", "VIII.", "IX.", "X."])

    if short_upper or numbered or roman:
        if len(stripped) <= 30:
            return 1
        if len(stripped) <= 60:
            return 2
        return 3
    return None


async def _ocr_page(file_path: str, page_idx: int) -> str:
    try:
        import httpx

        settings = _get_settings_safe()
        mineru_url = settings.get("multimodal_ocr_mineru_url")
        if mineru_url:
            async with httpx.AsyncClient(timeout=30.0) as client:
                with open(file_path, "rb") as f:
                    resp = await client.post(
                        f"{mineru_url.rstrip('/')}/ocr",
                        files={"file": f},
                        data={"page_index": str(page_idx)},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        return data.get("text", "")
    except Exception as exc:
        logger.debug(f"MinerU OCR page {page_idx} failed: {exc}")
    return ""


async def _extract_tables_from_page(page: Any, file_path: str, page_idx: int) -> list[PdfBlock]:
    tables: list[PdfBlock] = []
    try:
        import pypdfium2 as pdfium

        page_obj = page if isinstance(page, pdfium.PdfPage) else None
        if page_obj is None:
            return tables

        textpage = page_obj.get_textpage()
        table_text = textpage.get_text_range()
        textpage.close()

        if _looks_like_table(table_text):
            tables.append(
                PdfBlock(
                    block_type="table",
                    content=_format_table_text(table_text),
                    page=page_idx + 1,
                    caption=_extract_table_caption(table_text),
                )
            )
    except Exception as exc:
        logger.debug(f"table extraction page {page_idx} failed: {exc}")
    return tables


async def _extract_images_from_page(page: Any, file_path: str, page_idx: int) -> list[PdfBlock]:
    images: list[PdfBlock] = []
    try:
        import pypdfium2 as pdfium

        page_obj = page if isinstance(page, pdfium.PdfPage) else None
        if page_obj is None:
            return images

        try:
            bitmap = page_obj.render(scale=1.5)
            pil_image = bitmap.to_pil()

            caption = await _generate_image_caption(pil_image)
            if caption:
                images.append(
                    PdfBlock(
                        block_type="image",
                        content="",
                        page=page_idx + 1,
                        caption=caption,
                    )
                )
            else:
                images.append(
                    PdfBlock(
                        block_type="image",
                        content="[Image detected on page]",
                        page=page_idx + 1,
                    )
                )
        except Exception as exc:
            logger.debug(f"image render page {page_idx} failed: {exc}")
    except Exception:
        pass
    return images


async def _generate_image_caption(pil_image: Any) -> str:
    try:
        import base64
        import io

        import httpx

        settings = _get_settings_safe()
        vision_url = settings.get("multimodal_ocr_mineru_url") or ""
        if not vision_url:
            return ""

        buf = io.BytesIO()
        pil_image.save(buf, format="JPEG", quality=75)
        img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{vision_url.rstrip('/')}/caption",
                json={"image": img_b64, "prompt": "Describe this figure or diagram briefly in 1-2 sentences."},
            )
            if resp.status_code == 200:
                return resp.json().get("caption", "")
    except Exception as exc:
        logger.debug(f"image caption generation failed: {exc}")
    return ""


def _looks_like_table(text: str) -> bool:
    if not text or len(text.strip()) < 20:
        return False
    lines = text.strip().split("\n")
    if len(lines) < 3:
        return False
    separator_count = sum(1 for line in lines if set(line.strip()) <= {"-", "=", "|", " ", "_"})
    pipe_count = sum(1 for line in lines if "|" in line)
    return separator_count >= 1 or pipe_count >= 2


def _format_table_text(text: str) -> str:
    lines = text.strip().split("\n")
    formatted = []
    for line in lines:
        stripped = line.strip()
        if stripped and not all(c in "-|=_ " for c in stripped):
            formatted.append(stripped)
    return "\n".join(formatted[:50])


def _extract_table_caption(text: str) -> str | None:
    lines = text.strip().split("\n")
    for line in lines[:3]:
        stripped = line.strip().lower()
        if stripped.startswith(("table", "tab.", "图", "表")):
            return line.strip()[:200]
    return None


async def _fallback_pdf_deep(file_path: str) -> StructuredPdfContent:
    result = StructuredPdfContent()
    try:
        import httpx

        settings = _get_settings_safe()
        mineru_url = settings.get("multimodal_ocr_mineru_url")
        if mineru_url:
            async with httpx.AsyncClient(timeout=120.0) as client:
                with open(file_path, "rb") as f:
                    resp = await client.post(
                        f"{mineru_url.rstrip('/')}/parse",
                        files={"file": f},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        markdown = data.get("markdown", "") or data.get("text", "")
                        if markdown:
                            result.raw_text = markdown
                            result.blocks = [
                                PdfBlock(block_type="paragraph", content=para.strip(), page=1)
                                for para in markdown.split("\n\n")
                                if para.strip()
                            ]
                            result.pages = data.get("pages", 0) or 1
                            result.tables_found = data.get("tables", 0) or 0
                            result.images_found = data.get("images", 0) or 0
                            result.ocr_applied = True
                            return result
    except Exception as exc:
        logger.debug(f"fallback MinerU parse failed: {exc}")
    return result


async def _fallback_pdf_text(file_path: str) -> str:
    import re

    import aiofiles

    async with aiofiles.open(file_path, mode="rb") as f:
        raw = await f.read()
    text_bytes = re.findall(rb"[\x20-\x7e]{4,}", raw)
    return "\n".join(b.decode("ascii", errors="ignore") for b in text_bytes)
