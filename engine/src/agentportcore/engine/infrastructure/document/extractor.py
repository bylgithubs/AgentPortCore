from __future__ import annotations

import io
import re
from typing import Any
from urllib.parse import urlparse

_MIME_PDF = "application/pdf"
_MIME_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_MIME_DOC = "application/msword"
_MIME_PLAIN = "text/plain"
_MIME_MARKDOWN = "text/markdown"
_MIME_CSV = "text/csv"
_MIME_JSON = "application/json"

_EXT_TO_MIME: dict[str, str] = {
    ".pdf": _MIME_PDF,
    ".docx": _MIME_DOCX,
    ".doc": _MIME_DOC,
    ".txt": _MIME_PLAIN,
    ".md": _MIME_MARKDOWN,
    ".csv": _MIME_CSV,
    ".json": _MIME_JSON,
}

_MAX_CHARS = 200_000


def _url_to_key(url: str) -> str | None:
    parsed = urlparse(url)
    path = parsed.path.lstrip("/")
    if not path:
        return None
    for prefix in ("agentportcore-multimodal/", "multimodal/"):
        if path.startswith(prefix):
            return path[len(prefix):]
    return path


def _guess_mime(url: str, declared_mime: str | None) -> str | None:
    if declared_mime:
        return declared_mime.split(";")[0].strip()
    ext = url.rsplit(".", 1)[-1].lower() if "." in url else ""
    return _EXT_TO_MIME.get(f".{ext}")


class DocumentTextExtractor:
    async def extract(self, url: str, mime_type: str | None = None, filename: str | None = None) -> str:
        key = _url_to_key(url)
        if not key:
            raise ValueError(f"cannot derive object key from url={url}")

        store = self._get_store()
        data = await store.get(key)
        if data is None:
            data = await self._fallback_get_by_suffix(store, key)
        if data is None:
            raise FileNotFoundError(f"object_store.get returned None for key={key}")

        mime = _guess_mime(filename or url, mime_type)
        text = self._parse_bytes(data, mime)
        text = self._clean(text)
        if len(text) > _MAX_CHARS:
            text = text[:_MAX_CHARS] + f"\n\n... [truncated, original {len(text)} chars]"
        return text

    @staticmethod
    async def _fallback_get_by_suffix(store: Any, key: str) -> bytes | None:
        """store.get 依赖 current_tenant 上下文补 tenant/{tid}/ 前缀; 当 run 执行链路
        上下文缺失或 tid 不匹配时会返回 None。此处用 key 后缀扫描 bucket 定位真实对象
        (实际 key 形如 tenant/default/<key>), 作为不依赖上下文的兜底。"""
        try:
            client = store._get_client()
            bucket = store._bucket
        except Exception:
            return None
        norm_key = key.lstrip("/")
        suffix = "/" + norm_key
        try:
            matched = None
            for obj in client.list_objects(bucket, recursive=True):
                name = obj.object_name
                if name == norm_key or name.endswith(suffix):
                    matched = name
                    break
            if not matched:
                return None

            def _read() -> bytes:
                response = client.get_object(bucket, matched)
                return response.read()

            if hasattr(store, "_call_sync"):
                return await store._call_sync(_read)
            from anyio import to_thread

            return await to_thread.run_sync(_read)
        except Exception:
            return None

    def extract_sync(self, url: str, mime_type: str | None = None, filename: str | None = None) -> str:
        import asyncio

        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor() as pool:
                    return pool.submit(
                        asyncio.run, self.extract(url, mime_type, filename)
                    ).result()
        except RuntimeError:
            pass
        return asyncio.run(self.extract(url, mime_type, filename))

    def _parse_bytes(self, data: bytes, mime: str | None) -> str:
        if mime == _MIME_PDF:
            return self._parse_pdf(data)
        if mime == _MIME_DOCX:
            return self._parse_docx(data)
        if mime == _MIME_DOC:
            return self._parse_docx(data)
        if mime in (_MIME_PLAIN, _MIME_MARKDOWN, _MIME_CSV, _MIME_JSON, None):
            return self._parse_text(data)
        return self._parse_text(data)

    def _parse_pdf(self, data: bytes) -> str:
        try:
            from pypdf import PdfReader
        except ImportError:
            return "[pypdf not installed, cannot parse PDF]"
        try:
            reader = PdfReader(io.BytesIO(data))
            pages: list[str] = []
            for page in reader.pages:
                try:
                    pages.append(page.extract_text() or "")
                except Exception:
                    pages.append("")
            return "\n\n".join(pages)
        except Exception as exc:
            return f"[PDF parse failed: {exc}]"

    def _parse_docx(self, data: bytes) -> str:
        try:
            from docx import Document
        except ImportError:
            return "[python-docx not installed, cannot parse DOCX]"
        try:
            doc = Document(io.BytesIO(data))
            lines: list[str] = []
            for para in doc.paragraphs:
                if para.text.strip():
                    lines.append(para.text)
            for table in doc.tables:
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    lines.append(" | ".join(cells))
            return "\n".join(lines)
        except Exception as exc:
            return f"[DOCX parse failed: {exc}]"

    def _parse_text(self, data: bytes) -> str:
        for enc in ("utf-8", "gbk", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    @staticmethod
    def _clean(text: str) -> str:
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    @staticmethod
    def _get_store():
        from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store

        return get_multimodal_store()
