from __future__ import annotations


class VisionTool:
    def __init__(self, provider: str = "qwen-vl") -> None:
        self._provider = provider

    async def analyze(self, image_url: str, prompt: str) -> str:
        return (
            f"[Vision LLM skeleton] provider={self._provider} "
            f"image={image_url} prompt={prompt[:80]}..."
        )

    async def compare(self, image_url_a: str, image_url_b: str, prompt: str = "Compare these two images") -> dict:
        return {
            "provider": self._provider,
            "similar": False,
            "analysis": f"[Vision compare] {prompt[:60]}",
        }
