from __future__ import annotations

from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import BaseMessage, HumanMessage
from loguru import logger


class DocumentPreprocessMiddleware(AgentMiddleware):
    async def abefore_model(self, state: dict[str, Any], runtime=None) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        if not messages:
            return None

        from agentportcore.engine.infrastructure.document.extractor import DocumentTextExtractor

        extractor = DocumentTextExtractor()
        modified = False
        new_messages: list[BaseMessage] = []

        for msg in messages:
            if not isinstance(msg, HumanMessage):
                new_messages.append(msg)
                continue

            content = msg.content
            if not isinstance(content, list):
                new_messages.append(msg)
                continue

            rebuilt_blocks: list[dict[str, Any]] = []
            for block in content:
                if not isinstance(block, dict):
                    rebuilt_blocks.append(block)
                    continue

                btype = block.get("type", "")
                if btype not in ("file", "document"):
                    rebuilt_blocks.append(block)
                    continue

                inner = block.get("file") or {}
                url = inner.get("file_url") if isinstance(inner, dict) else None
                if not url:
                    url = block.get("url", "")

                if not url:
                    rebuilt_blocks.append(block)
                    continue

                mime = inner.get("mime_type") if isinstance(inner, dict) else None
                fname = inner.get("file_name") if isinstance(inner, dict) else None
                if not fname:
                    meta = block.get("metadata") if isinstance(block.get("metadata"), dict) else None
                    if meta:
                        fname = meta.get("filename") or meta.get("file_name")

                try:
                    text = await extractor.extract(url, mime_type=mime, filename=fname)
                    label = fname or url.rsplit("/", 1)[-1].split("?")[0] or "document"
                    rebuilt_blocks.append({
                        "type": "text",
                        "text": f"[文档附件: {label}]\n{text}",
                    })
                    modified = True
                    logger.info(f"document_preprocess: extracted {len(text)} chars from {url[:80]}")
                except Exception as exc:
                    logger.warning(f"document_preprocess: failed to extract {url[:80]}: {exc}")
                    rebuilt_blocks.append({
                        "type": "text",
                        "text": f"[文档附件解析失败: {fname or url[:60]} — {exc}]",
                    })
                    modified = True

            if modified:
                new_msg = msg.model_copy() if hasattr(msg, "model_copy") else msg
                new_msg.content = rebuilt_blocks
                new_messages.append(new_msg)
            else:
                new_messages.append(msg)

        if modified:
            return {"messages": new_messages}
        return None


async def document_preprocess_hook(state: dict[str, Any]) -> dict[str, Any]:
    messages = state.get("messages") or []
    if not messages:
        return {"llm_input_messages": messages}

    mw = DocumentPreprocessMiddleware()
    result = await mw.abefore_model({"messages": messages}, None)
    if result and "messages" in result:
        return {"llm_input_messages": result["messages"]}
    return {"llm_input_messages": messages}


def _block_url(block: dict[str, Any]) -> str:
    url = block.get("url") or block.get("image_url") or block.get("data") or ""
    if isinstance(url, dict):
        url = url.get("url", "")
    return url or ""


_IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "bmp", "webp", "tiff", "tif", "svg"}


def _is_image_block(block: dict[str, Any]) -> bool:
    if block.get("type") in ("image", "image_url"):
        return True
    mime = str(block.get("mime_type") or "")
    if mime.startswith("image/"):
        return True
    url = _block_url(block)
    ext = url.rsplit(".", 1)[-1].lower().split("?")[0] if "." in url else ""
    return ext in _IMAGE_EXTS


def _is_valid_ocr(text: str | None) -> bool:
    if not text:
        return False
    return not text.startswith("[OCR")


async def preprocess_content_blocks(content_blocks: Any) -> Any:
    """统一入口：把领域格式的 file/document/pdf/image 附件解析为文本 block。

    某些模型（如 dashscope 兼容端点）不支持 OpenAI file/image_url content block，
    直接透传会导致 400 且异常被上层吞掉、返回空答案。在消息构造层统一把附件
    展开为纯文本，覆盖所有 agent 路径（含 SwarmV20 子图），不依赖各 graph 的中间件注册。
    解析失败时降级为提示文本 block，确保不会把非法 block 发给模型。
    图片按 mime/扩展名识别（兼容前端误标为 document 的情况），统一走 OCR，
    避免二进制被当作文本 decode 产生乱码。
    """
    if not content_blocks or not isinstance(content_blocks, list):
        return content_blocks

    from agentportcore.engine.infrastructure.document.extractor import DocumentTextExtractor

    extractor = DocumentTextExtractor()

    image_urls: list[str] = []
    for block in content_blocks:
        if isinstance(block, dict) and _is_image_block(block):
            url = _block_url(block)
            if url:
                image_urls.append(url)

    ocr_map: dict[str, str] = {}
    if image_urls:
        try:
            from agentportcore.engine.agents.middlewares.image_input import _ocr_urls_async

            ocr_map = dict(await _ocr_urls_async(image_urls))
        except Exception as exc:
            logger.warning(f"preprocess_content_blocks: ocr failed: {exc}")

    result: list[Any] = []
    for block in content_blocks:
        if not isinstance(block, dict):
            result.append(block)
            continue

        if _is_image_block(block):
            url = _block_url(block)
            label = block.get("file_name") or (url.rsplit("/", 1)[-1].split("?")[0] if url else "image") or "image"
            ocr_text = ocr_map.get(url) if url else None
            if _is_valid_ocr(ocr_text):
                result.append({"type": "text", "text": f"[图片附件: {label}]\n{ocr_text}"})
            else:
                result.append({"type": "text", "text": f"[图片附件: {label} (未能识别出文字内容)]"})
            continue

        btype = block.get("type", "")
        if btype in ("document", "pdf", "file"):
            url = _block_url(block)
            if not url:
                result.append(block)
                continue
            mime = block.get("mime_type")
            fname = block.get("file_name")
            if not fname and isinstance(block.get("metadata"), dict):
                fname = block["metadata"].get("filename") or block["metadata"].get("file_name")
            try:
                text = await extractor.extract(url, mime_type=mime, filename=fname)
                label = fname or url.rsplit("/", 1)[-1].split("?")[0] or "document"
                result.append({"type": "text", "text": f"[文档附件: {label}]\n{text}"})
                logger.info(f"preprocess_content_blocks: extracted {len(text)} chars from {url[:80]}")
            except Exception as exc:
                logger.warning(f"preprocess_content_blocks: extract failed {url[:80]}: {exc}")
                result.append({"type": "text", "text": f"[文档附件无法访问: {fname or url[:60]}]"})
        else:
            result.append(block)

    return result