from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider


def _ocr_handler() -> Callable[..., Any]:
    async def _ocr(image_url: str, **kwargs: Any) -> str:
        return await get_multimodal_provider().ocr(image_url)

    return _ocr


def _vision_handler() -> Callable[..., Any]:
    async def _vision_analyze(image_url: str, prompt: str, **kwargs: Any) -> str:
        return await get_multimodal_provider().vision_analyze(image_url, prompt)

    return _vision_analyze


def _table_extract_handler() -> Callable[..., Any]:
    async def _table_extract(image_url: str, **kwargs: Any) -> str:
        return await get_multimodal_provider().table_extract(image_url)

    return _table_extract


def _image_gen_handler() -> Callable[..., Any]:
    async def _generate_image(prompt: str, size: str = "1024x1024", **kwargs: Any) -> str:
        return await get_multimodal_provider().generate_image(prompt, size)

    return _generate_image


def _transcribe_handler() -> Callable[..., Any]:
    async def _transcribe(audio_url: str, **kwargs: Any) -> str:
        return await get_multimodal_provider().transcribe(audio_url)

    return _transcribe


def get_multimodal_tools() -> list[dict[str, Any]]:
    """返回多模态 MCP 工具定义列表，复用 engine 的 DefaultMultimodalProvider。"""
    return [
        {
            "name": "ocr",
            "description": "对图片进行 OCR 文字识别，返回识别出的文本",
            "input_schema": {
                "type": "object",
                "properties": {
                    "image_url": {"type": "string", "description": "图片 URL（HTTP/HTTPS 或 minio://）"},
                },
                "required": ["image_url"],
            },
            "handler": _ocr_handler(),
        },
        {
            "name": "vision_analyze",
            "description": "使用视觉 LLM 分析图片，根据 prompt 返回分析结果",
            "input_schema": {
                "type": "object",
                "properties": {
                    "image_url": {"type": "string", "description": "图片 URL（HTTP/HTTPS 或 minio://）"},
                    "prompt": {"type": "string", "description": "分析指令，例如 '描述这张图片'"},
                },
                "required": ["image_url", "prompt"],
            },
            "handler": _vision_handler(),
        },
        {
            "name": "table_extract",
            "description": "从图片中提取表格，返回 Markdown 格式的表格内容",
            "input_schema": {
                "type": "object",
                "properties": {
                    "image_url": {"type": "string", "description": "包含表格的图片 URL"},
                },
                "required": ["image_url"],
            },
            "handler": _table_extract_handler(),
        },
        {
            "name": "image_generate",
            "description": "根据文本 prompt 生成图片，返回生成图片的 URL",
            "input_schema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "图片描述文本"},
                    "size": {"type": "string", "description": "图片尺寸，如 1024x1024", "default": "1024x1024"},
                },
                "required": ["prompt"],
            },
            "handler": _image_gen_handler(),
        },
        {
            "name": "audio_transcribe",
            "description": "对音频文件进行语音转写，返回识别出的文本",
            "input_schema": {
                "type": "object",
                "properties": {
                    "audio_url": {"type": "string", "description": "音频文件 URL（HTTP/HTTPS 或 minio://）"},
                },
                "required": ["audio_url"],
            },
            "handler": _transcribe_handler(),
        },
    ]


__all__ = ["get_multimodal_tools"]
