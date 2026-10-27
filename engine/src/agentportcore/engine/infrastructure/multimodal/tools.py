from __future__ import annotations

from loguru import logger


async def register_multimodal_tools() -> None:
    from agentportcore.engine.infrastructure.multimodal.provider import (
        get_multimodal_provider,
    )
    from agentportcore.engine.interfaces.tool_registry import tool_registry
    from agentportcore.engine.server.schemas import RegisteredTool

    async def _vision_analyze(image_url: str, prompt: str) -> str:
        return await get_multimodal_provider().vision_analyze(image_url, prompt)

    async def _image_ocr(image_url: str, languages: list[str] | None = None) -> str:
        return await get_multimodal_provider().ocr(image_url)

    async def _audio_transcribe(audio_url: str, language: str | None = None) -> str:
        return await get_multimodal_provider().transcribe(audio_url)

    async def _generate_image(prompt: str, size: str = "square_hd") -> str:
        return await get_multimodal_provider().generate_image(prompt, size)

    def _upload(object_key: str) -> str:
        return f"object_key={object_key} (use /v1/multimodal/upload endpoint for actual uploads)"

    async def _table_extract(image_url: str) -> str:
        return await get_multimodal_provider().table_extract(image_url)

    tool_registry.register(
        RegisteredTool(
            tool_id="multimodal_vision_analyze",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {
                    "image_url": {"type": "string", "description": "HTTP/HTTPS URL of the image"},
                    "prompt": {"type": "string", "description": "What to analyze / extract from the image"},
                },
                "required": ["image_url", "prompt"],
            },
            capabilities=["multimodal", "vision"],
        ),
        callable_fn=_vision_analyze,
    )

    tool_registry.register(
        RegisteredTool(
            tool_id="multimodal_image_ocr",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {
                    "image_url": {"type": "string", "description": "HTTP/HTTPS URL of the image containing text"},
                    "languages": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional language hints, e.g. ['ch', 'en']",
                    },
                },
                "required": ["image_url"],
            },
            capabilities=["multimodal", "ocr"],
        ),
        callable_fn=_image_ocr,
    )

    tool_registry.register(
        RegisteredTool(
            tool_id="multimodal_audio_transcribe",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {
                    "audio_url": {"type": "string", "description": "HTTP/HTTPS URL of the audio file"},
                    "language": {"type": "string", "description": "Optional language hint, e.g. 'zh', 'en'"},
                },
                "required": ["audio_url"],
            },
            capabilities=["multimodal", "asr"],
        ),
        callable_fn=_audio_transcribe,
    )

    tool_registry.register(
        RegisteredTool(
            tool_id="multimodal_generate_image",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Text prompt describing the image to generate"},
                    "size": {
                        "type": "string",
                        "enum": ["square_hd", "square", "portrait_4_3", "portrait_16_9", "landscape_4_3", "landscape_16_9"],
                        "default": "square_hd",
                    },
                },
                "required": ["prompt"],
            },
            capabilities=["multimodal", "image_generation"],
        ),
        callable_fn=_generate_image,
    )

    tool_registry.register(
        RegisteredTool(
            tool_id="multimodal_upload",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {
                    "object_key": {"type": "string", "description": "existing object key to reference (e.g. from prior upload response)"},
                },
                "required": ["object_key"],
            },
            capabilities=["multimodal", "file_reference"],
        ),
        callable_fn=_upload,
    )

    tool_registry.register(
        RegisteredTool(
            tool_id="multimodal_table_extract",
            source="builtin",
            tool_schema={
                "type": "object",
                "properties": {
                    "image_url": {"type": "string", "description": "HTTP/HTTPS URL of the image containing a table"},
                },
                "required": ["image_url"],
            },
            capabilities=["multimodal", "table_ocr", "paddlex"],
        ),
        callable_fn=_table_extract,
    )

    logger.info("ToolRegistry: 6 multimodal builtin tools registered (with callable handlers)")
