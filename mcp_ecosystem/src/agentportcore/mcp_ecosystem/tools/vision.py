from __future__ import annotations


class VisionTool:
    """视觉分析工具，复用 engine 的 DefaultMultimodalProvider。"""

    def __init__(self, provider: str = "default") -> None:
        self._provider = provider

    async def analyze(self, image_url: str, prompt: str) -> str:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        return await get_multimodal_provider().vision_analyze(image_url, prompt)

    async def compare(self, image_url_a: str, image_url_b: str, prompt: str = "Compare these two images") -> dict:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        analysis_a = await provider.vision_analyze(image_url_a, prompt)
        analysis_b = await provider.vision_analyze(image_url_b, prompt)
        return {
            "provider": self._provider,
            "similar": analysis_a == analysis_b,
            "analysis_a": analysis_a,
            "analysis_b": analysis_b,
        }
