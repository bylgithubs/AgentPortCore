from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware.types import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage


_IMAGE_ERROR_TERMS = ("image", "vision", "multimodal", "multi-modal", "image_url")
_REJECTION_TERMS = (
    "does not support",
    "no endpoints found",
    "not allowed",
    "not a vlm",
    "not supported",
    "text-only",
    "unsupported",
    "invalid_image_url",
    "image_url",
    "content_blocks",
)


class ImageInputCompatibilityMiddleware(AgentMiddleware[Any, Any, Any]):
    def __init__(self, ocr_on_fallback: bool = True, pre_ocr: bool = True) -> None:
        super().__init__()
        self.ocr_on_fallback = ocr_on_fallback
        self.pre_ocr = pre_ocr

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelResponse:
        image_urls = _extract_image_urls(request.messages)
        if image_urls and self.pre_ocr:
            request = _pre_ocr_human_messages(request, image_urls)
        try:
            return handler(request)
        except Exception as exc:
            if image_urls and _is_image_rejection(exc):
                return _ocr_fallback_sync(image_urls)
            raise

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        image_urls = _extract_image_urls(request.messages)
        if image_urls and self.pre_ocr:
            request = await _pre_ocr_human_messages_async(request, image_urls)
        try:
            return await handler(request)
        except Exception as exc:
            if image_urls and _is_image_rejection(exc):
                return await _ocr_fallback_async(image_urls)
            raise


def _extract_image_urls(messages: list[Any]) -> list[str]:
    urls: list[str] = []
    for msg in messages:
        content = getattr(msg, "content", None)
        blocks = getattr(msg, "content_blocks", None)
        if isinstance(content, list):
            blocks = content
        if not blocks:
            continue
        for block in blocks:
            if isinstance(block, dict):
                btype = block.get("type", "")
                if btype in ("image", "image_url"):
                    url = block.get("url") or block.get("image_url") or ""
                    if isinstance(url, dict):
                        url = url.get("url", "")
                    if url and url not in urls:
                        urls.append(url)
    return urls


def _ocr_urls_sync(image_urls: list[str]) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    try:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        for url in image_urls:
            try:
                results.append((url, provider.ocr(url)))
            except Exception as exc:
                results.append((url, f"[OCR failed: {exc}]"))
    except Exception as exc:
        for url in image_urls:
            results.append((url, f"[OCR component unavailable: {exc}]"))
    return results


async def _ocr_urls_async(image_urls: list[str]) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    try:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        for url in image_urls:
            try:
                results.append((url, await provider.ocr(url)))
            except Exception as exc:
                results.append((url, f"[OCR failed: {exc}]"))
    except Exception as exc:
        for url in image_urls:
            results.append((url, f"[OCR component unavailable: {exc}]"))
    return results


def _replace_images_with_ocr_text(msg: Any, ocr_map: dict[str, str]) -> Any:
    content = getattr(msg, "content", None)
    if not isinstance(content, list):
        return msg

    replaced = False
    new_blocks: list[dict] = []
    for block in content:
        if not isinstance(block, dict):
            new_blocks.append(block)
            continue
        btype = block.get("type", "")
        if btype in ("image", "image_url"):
            url = block.get("url")
            if not url:
                iu = block.get("image_url")
                if isinstance(iu, dict):
                    url = iu.get("url", "")
                else:
                    url = iu or ""
            if isinstance(url, dict):
                url = url.get("url", "")
            text = ocr_map.get(url, "")
            if text:
                new_blocks.append({"type": "text", "text": f"[Image OCR for {url[:80]}]\n{text}"})
                replaced = True
                continue
        new_blocks.append(block)

    if not replaced:
        return msg

    new_msg = msg.model_copy() if hasattr(msg, "model_copy") else type(msg)(content=new_blocks)
    new_msg.content = new_blocks
    return new_msg


def _pre_ocr_human_messages(request: ModelRequest, image_urls: list[str]) -> ModelRequest:
    ocr_map = dict(_ocr_urls_sync(image_urls))
    new_messages = [_replace_images_with_ocr_text(m, ocr_map) for m in request.messages]
    request.messages = new_messages
    return request


async def _pre_ocr_human_messages_async(request: ModelRequest, image_urls: list[str]) -> ModelRequest:
    ocr_map = dict(await _ocr_urls_async(image_urls))
    new_messages = [_replace_images_with_ocr_text(m, ocr_map) for m in request.messages]
    request.messages = new_messages
    return request


def _ocr_fallback_sync(image_urls: list[str]) -> ModelResponse:
    text = _build_ocr_fallback_text(image_urls, is_async=False)
    return ModelResponse(result=[AIMessage(content=text)])


async def _ocr_fallback_async(image_urls: list[str]) -> ModelResponse:
    text = await _build_ocr_fallback_text_async(image_urls)
    return ModelResponse(result=[AIMessage(content=text)])


def _build_ocr_fallback_text(image_urls: list[str], is_async: bool = False) -> str:
    lines = ["[模型不支持图片输入，已尝试 OCR 解析图片文字]"]
    try:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        for url in image_urls:
            try:
                result = provider.ocr(url)
                lines.append(f"\n[图片: {url[:80]}]\n{result}")
            except Exception as exc:
                lines.append(f"\n[图片: {url[:80]}] OCR 失败: {exc}")
    except Exception as exc:
        lines.append(f"OCR 组件不可用: {exc}")
    return "\n".join(lines)


async def _build_ocr_fallback_text_async(image_urls: list[str]) -> str:
    lines = ["[模型不支持图片输入，已尝试 OCR 解析图片文字]"]
    try:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        for url in image_urls:
            try:
                result = await provider.ocr(url)
                lines.append(f"\n[图片: {url[:80]}]\n{result}")
            except Exception as exc:
                lines.append(f"\n[图片: {url[:80]}] OCR 失败: {exc}")
    except Exception as exc:
        lines.append(f"OCR 组件不可用: {exc}")
    return "\n".join(lines)


def _is_image_rejection(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", None)
    if status_code not in {400, 404, 415, 422, 500} and not isinstance(exc, (ValueError, TypeError)):
        return False
    detail = str(exc).lower()
    has_image_term = any(term in detail for term in _IMAGE_ERROR_TERMS)
    has_rejection_term = any(term in detail for term in _REJECTION_TERMS)
    return has_image_term and has_rejection_term