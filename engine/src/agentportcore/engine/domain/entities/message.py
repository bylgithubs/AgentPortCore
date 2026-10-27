from __future__ import annotations

import re
from typing import Any

_ALLOWED_BLOCK_TYPES = {"text", "image", "image_url", "audio", "video", "document", "pdf", "file", "tool_use", "tool_result"}
_URL_RE = re.compile(r"^https?://[A-Za-z0-9._\-/:?#\[\]@!$&'()*+,;=%]+$")
_DATA_URL_RE = re.compile(r"^data:(image|audio|video|application)/[a-zA-Z0-9.+\-]+;base64,[A-Za-z0-9+/=]+$")


def validate_content_blocks(blocks: Any) -> list[dict]:
    """Validate + normalize raw content_blocks from API request.

    - Rejects unknown block types.
    - Rejects non-http(s) / non-data URLs for media blocks.
    - Drops empty text blocks.
    - Returns a clean list suitable for downstream storage & LLM calls.
    """
    if blocks is None:
        return []
    if not isinstance(blocks, list):
        raise ValueError("content_blocks must be a list")

    clean: list[dict] = []
    for i, b in enumerate(blocks):
        if not isinstance(b, dict):
            raise ValueError(f"content_blocks[{i}]: expected dict, got {type(b).__name__}")

        btype = (b.get("type") or "text").lower().strip()
        if btype not in _ALLOWED_BLOCK_TYPES:
            raise ValueError(f"content_blocks[{i}]: unknown type '{btype}', allowed={sorted(_ALLOWED_BLOCK_TYPES)}")

        normalized: dict[str, Any] = {"type": btype}

        if btype == "text":
            text = (b.get("text") or b.get("content") or "")
            if not isinstance(text, str):
                raise ValueError(f"content_blocks[{i}].text must be str")
            text = text.strip()
            if text:
                normalized["text"] = text
                clean.append(normalized)
            continue

        url = b.get("url") or b.get("image_url") or b.get("data") or ""
        if isinstance(url, dict):
            url = url.get("url", "")
        if not isinstance(url, str) or not url.strip():
            raise ValueError(f"content_blocks[{i}].url is required for type={btype}")
        url = url.strip()
        if not _URL_RE.match(url) and not _DATA_URL_RE.match(url):
            raise ValueError(
                f"content_blocks[{i}].url must be http(s) URL or data URL, got: {url[:80]}"
            )
        normalized["url"] = url

        mime = b.get("mime_type") or b.get("mime")
        if isinstance(mime, str) and mime:
            normalized["mime_type"] = mime

        meta = b.get("metadata")
        if isinstance(meta, dict) and meta:
            normalized["metadata"] = meta

        clean.append(normalized)

    return clean


def message_content_to_langchain(raw_text: Any, content_blocks: Any = None) -> Any:
    if isinstance(content_blocks, list) and len(content_blocks) > 0:
        blocks: list[dict] = []
        if raw_text:
            blocks.append({"type": "text", "text": str(raw_text)})
        for block in content_blocks:
            if not isinstance(block, dict):
                continue
            normalized = _normalize_block(block)
            if normalized is not None:
                blocks.append(normalized)
        if len(blocks) == 0:
            return str(raw_text) if raw_text else ""
        if len(blocks) == 1 and blocks[0]["type"] == "text":
            return blocks[0]["text"]
        return blocks
    if raw_text is None:
        return ""
    return raw_text


def _normalize_block(block: dict) -> dict | None:
    btype = block.get("type", "text").lower()
    if btype in ("text",):
        text = block.get("text") or block.get("content") or ""
        if text:
            return {"type": "text", "text": text}
        return None
    if btype in ("image", "image_url"):
        url = block.get("url") or block.get("image_url") or block.get("data", "")
        if isinstance(url, dict):
            url = url.get("url", "")
        if url:
            return {"type": "image_url", "image_url": {"url": url}}
        return None
    if btype in ("audio",):
        audio_url = block.get("url") or block.get("data") or ""
        if audio_url:
            return {"type": "input_audio", "input_audio": {"data": audio_url}}
        return None
    if btype in ("document", "pdf", "file"):
        doc_url = block.get("url") or block.get("data") or ""
        mime = block.get("mime_type") or ""
        if doc_url:
            inner: dict[str, Any] = {"file_url": doc_url}
            if mime:
                inner["mime_type"] = mime
            fname = ""
            meta = block.get("metadata")
            if isinstance(meta, dict):
                fname = meta.get("filename") or meta.get("file_name") or ""
            if not fname:
                fname = doc_url.rsplit("/", 1)[-1].split("?")[0]
            if fname:
                inner["file_name"] = fname
            return {"type": "file", "file": inner}
        return None
    return None
