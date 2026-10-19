from __future__ import annotations

import httpx
from agentmesh.contracts.run import EngineHealth, RunRequest, RunResponse, RunSummary
from agentmesh.shared.config.settings import get_settings


class HttpEngineClient:
    """EnginePort HTTP 实现。Layer4 通过 HTTP 调用 Layer3 引擎 API。"""

    def __init__(self, base_url: str | None = None):
        self.base_url = base_url or get_settings().ENGINE_URL
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(60.0),
        )

    async def create_run(self, request: RunRequest) -> RunResponse:
        resp = await self._client.post("/api/v1/runs", json=request.model_dump())
        resp.raise_for_status()
        return RunResponse(**resp.json())

    async def get_run(self, run_id: str) -> RunResponse:
        resp = await self._client.get(f"/api/v1/runs/{run_id}")
        resp.raise_for_status()
        return RunResponse(**resp.json())

    async def cancel_run(self, run_id: str, reason: str | None = None) -> None:
        resp = await self._client.post(f"/api/v1/runs/{run_id}/cancel", params={"reason": reason})
        resp.raise_for_status()

    async def resume_run(self, run_id: str, checkpoint_id: str | None = None) -> RunResponse:
        raise NotImplementedError("resume_run not yet implemented")

    async def list_runs(self, thread_id: str, limit: int = 50) -> list[RunSummary]:
        resp = await self._client.get("/api/v1/runs", params={"thread_id": thread_id, "limit": limit})
        resp.raise_for_status()
        return [RunSummary(**r) for r in resp.json()]

    def stream_run(self, run_id: str, resume_from_seq: int | None = None):
        import json

        async def gen():
            url = f"{self.base_url}/api/v1/runs/{run_id}/stream"
            params = {"resume_from_seq": resume_from_seq} if resume_from_seq else None
            async with httpx.AsyncClient(timeout=None) as sse_client, sse_client.stream("GET", url, params=params) as resp:  # noqa: S113
                async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            data_str = line[5:].strip()
                            try:
                                yield json.loads(data_str)
                            except json.JSONDecodeError:
                                yield {"data": data_str}

        return gen()

    async def health(self) -> EngineHealth:
        resp = await self._client.get("/health")
        resp.raise_for_status()
        return EngineHealth(**resp.json())


_engine_client: HttpEngineClient | None = None


def get_engine_client() -> HttpEngineClient:
    global _engine_client
    if _engine_client is None:
        _engine_client = HttpEngineClient()
    return _engine_client
