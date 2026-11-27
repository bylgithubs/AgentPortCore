from __future__ import annotations

from typing import Any

import httpx

from .errors import AuthzUpstreamError


class OPAClient:
    """OPA HTTP API 客户端 (官方引擎 + 轻量绑定).

    评估路径: POST /v1/data/<policy_path> with input.
    期望返回 {"result": {"allow": bool, "reason": str}}.
    网络/上游错误抛出 AuthzUpstreamError, 由上层按 ABAC 模式处理.
    """

    def __init__(
        self,
        base_url: str,
        policy_path: str = "agentportcore/authz",
        timeout: float = 2.0,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._policy_path = policy_path.strip("/")
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._owned = client is None

    async def aclose(self) -> None:
        if self._owned:
            await self._client.aclose()

    async def evaluate(self, data: dict[str, Any]) -> dict[str, Any]:
        """评估 ABAC 策略. 返回 {"allow": bool, "reason": str}.

        data 是 OPA input: {subject, resource, action, env}.
        """
        url = f"{self._base}/v1/data/{self._policy_path}"
        try:
            resp = await self._client.post(url, json={"input": data})
        except httpx.HTTPError as exc:
            raise AuthzUpstreamError(f"opa request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthzUpstreamError(f"opa HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            payload = resp.json()
        except ValueError as exc:
            raise AuthzUpstreamError(f"opa non-json: {exc}") from exc
        result = payload.get("result") or {}
        if not isinstance(result, dict):
            return {"allow": True, "reason": "opa_empty_result"}
        return {
            "allow": bool(result.get("allow", True)),
            "reason": str(result.get("reason", "")),
        }
