from __future__ import annotations


class ImageGenTool:
    """图像生成工具，复用 engine 的 DefaultMultimodalProvider。"""

    def __init__(self, provider: str = "default") -> None:
        self._provider = provider

    async def generate(
        self, prompt: str, size: str = "1024x1024", n: int = 1, negative_prompt: str | None = None
    ) -> list[str]:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        results: list[str] = []
        for _ in range(n):
            url = await provider.generate_image(prompt, size)
            results.append(url)
        return results
