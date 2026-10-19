from __future__ import annotations


class ImageGenTool:
    def __init__(self, provider: str = "qwen-image") -> None:
        self._provider = provider

    async def generate(
        self, prompt: str, size: str = "1024x1024", n: int = 1, negative_prompt: str | None = None
    ) -> list[str]:
        results = []
        for i in range(n):
            results.append(
                f"minio://generated/{self._provider}_v1_{prompt[:40]}_{size}_{i}.png"
            )
        return results
