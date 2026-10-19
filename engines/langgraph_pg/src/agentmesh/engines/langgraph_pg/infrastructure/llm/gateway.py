from __future__ import annotations

from agentmesh.shared.config.settings import get_settings


class DefaultLLMGateway:
    async def chat(self, messages: list[dict], model: str | None = None) -> dict:
        s = get_settings()
        provider = s.LLM_PROVIDER
        target_model = model or s.LLM_MODEL

        if provider == "openai" and s.LLM_API_KEY:
            try:
                import httpx

                base_url = s.LLM_BASE_URL or "https://api.openai.com/v1"
                async with httpx.AsyncClient(timeout=60.0) as client:
                    resp = await client.post(
                        f"{base_url}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {s.LLM_API_KEY}",
                            "Content-Type": "application/json",
                        },
                        json={"model": target_model, "messages": messages},
                    )
                    if resp.status_code == 200:
                        return resp.json()
            except ImportError:
                pass
            except Exception as e:
                from loguru import logger

                logger.warning(f"LLM call failed: {e}")

        return {"choices": [{"message": {"content": "LLM not configured (mock response)"}}]}

    async def stream(self, messages: list[dict], model: str | None = None):
        yield {"content": "stream not implemented", "delta": ""}
