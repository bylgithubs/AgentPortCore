from __future__ import annotations

import httpx
from agentportcore.contracts.run import EngineHealth, RunRequest, RunResponse, RunSummary
from agentportcore.shared.config.settings import get_settings


class HttpEngineClient:
    """EnginePort 的 HTTP 实现。

    Layer4 产品通过 HTTP 调用 Layer3 引擎 API，
    支持 engine_slug → base_url 映射的多引擎路由。
    """

    def __init__(
        self,
        engines_map: dict[str, str] | None = None,
        default_engine_slug: str | None = None,
    ):
        settings = get_settings()
        self._engines_map = engines_map or settings.ENGINES_MAP
        self._default_slug = default_engine_slug or settings.DEFAULT_ENGINE_SLUG
        self._clients: dict[str, httpx.AsyncClient] = {
            slug: httpx.AsyncClient(base_url=url, timeout=httpx.Timeout(60.0))
            for slug, url in self._engines_map.items()
        }

    def _resolve_client(self, engine_slug: str | None = None) -> httpx.AsyncClient:
        slug = engine_slug or self._default_slug
        client = self._clients.get(slug)
        if client is None:
            available = list(self._engines_map.keys())
            raise ValueError(f"Unknown engine_slug: {slug}. Available: {available}")
        return client

    def list_engines(self) -> list[dict[str, str]]:
        return [
            {"engine_slug": slug, "base_url": url, "is_default": slug == self._default_slug}
            for slug, url in self._engines_map.items()
        ]

    async def create_run(self, request: RunRequest) -> RunResponse:
        client = self._resolve_client(request.engine_slug)
        resp = await client.post("/api/v1/runs", json=request.model_dump())
        resp.raise_for_status()
        return RunResponse(**resp.json())

    async def get_run(self, run_id: str) -> RunResponse:
        client = self._resolve_client()
        resp = await client.get(f"/api/v1/runs/{run_id}")
        resp.raise_for_status()
        return RunResponse(**resp.json())

    async def cancel_run(self, run_id: str, reason: str | None = None) -> None:
        client = self._resolve_client()
        resp = await client.post(f"/api/v1/runs/{run_id}/cancel", params={"reason": reason})
        resp.raise_for_status()

    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> RunResponse:
        client = self._resolve_client()
        resp = await client.post(
            f"/api/v1/runs/{run_id}/resume",
            json={"checkpoint_id": checkpoint_id} if checkpoint_id else {},
        )
        resp.raise_for_status()
        return RunResponse(**resp.json())

    async def list_runs(self, thread_id: str, limit: int = 50) -> list[RunSummary]:
        client = self._resolve_client()
        resp = await client.get("/api/v1/runs", params={"thread_id": thread_id, "limit": limit})
        resp.raise_for_status()
        return [RunSummary(**r) for r in resp.json()]

    def stream_run(self, run_id: str, resume_from_seq: int | None = None):
        import json

        async def gen():
            client = self._resolve_client()
            url = f"{client.base_url}/api/v1/runs/{run_id}/stream"
            params = {"resume_from_seq": resume_from_seq} if resume_from_seq else None
            async with (
                httpx.AsyncClient(timeout=None) as sse_client,
                sse_client.stream("GET", url, params=params) as resp,
            ):
                async for line in resp.aiter_lines():
                    if line.startswith("data:"):
                        data_str = line[5:].strip()
                        try:
                            yield json.loads(data_str)
                        except json.JSONDecodeError:
                            yield {"data": data_str}

        return gen()

    async def health(self) -> EngineHealth:
        client = self._resolve_client()
        resp = await client.get("/health")
        resp.raise_for_status()
        return EngineHealth(**resp.json())


_engine_client: HttpEngineClient | None = None


def get_engine_client() -> HttpEngineClient:
    global _engine_client
    if _engine_client is None:
        _engine_client = HttpEngineClient()
    return _engine_client
