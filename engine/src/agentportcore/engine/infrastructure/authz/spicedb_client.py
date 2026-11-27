from __future__ import annotations

from typing import Any

import httpx

from .errors import AuthzUpstreamError

PERMISSION_HAS = "PERMISSIONSHIP_HAS_PERMISSION"
PERMISSION_NO = "PERMISSIONSHIP_NO_PERMISSION"


def _obj(obj_type: str, obj_id: str) -> dict[str, str]:
    return {"objectType": obj_type, "objectId": str(obj_id)}


def _subject(obj_type: str, obj_id: str) -> dict[str, Any]:
    return {"object": _obj(obj_type, obj_id)}


def _consistency(fully: bool) -> dict[str, bool]:
    return {"fullyConsistent": True} if fully else {"minimizeLatency": True}


class SpiceDBClient:
    """SpiceDB HTTP 网关 (v1 JSON API) 客户端.

    官方引擎 + 自研轻量客户端绑定 (避免重型 gRPC 依赖, 7.17.2 退化 HTTP/JSON).
    所有网络/上游错误抛出 AuthzUpstreamError, 由上层 fail-close.
    """

    def __init__(
        self,
        base_url: str,
        token: str = "",
        timeout: float = 3.0,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = client or httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout)
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._owned = client is None

    async def aclose(self) -> None:
        if self._owned:
            await self._client.aclose()

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self._client.post(path, json=body, headers=self._headers)
        except httpx.HTTPError as exc:  # network / timeout
            raise AuthzUpstreamError(f"spicedb request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthzUpstreamError(f"spicedb {path} -> HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            return resp.json()
        except ValueError as exc:
            raise AuthzUpstreamError(f"spicedb {path} non-json response: {exc}") from exc

    async def check(
        self,
        resource_type: str,
        resource_id: str,
        permission: str,
        subject_type: str,
        subject_id: str,
        *,
        fully_consistent: bool = False,
    ) -> str:
        body = {
            "resource": _obj(resource_type, resource_id),
            "permission": permission,
            "subject": _subject(subject_type, subject_id),
            "consistency": _consistency(fully_consistent),
        }
        data = await self._post("/v1/permissions/check", body)
        return data.get("permissionship", PERMISSION_NO)

    async def bulk_check(
        self,
        items: list[dict[str, Any]],
        *,
        fully_consistent: bool = False,
    ) -> list[dict[str, Any]]:
        body = {"items": items, "consistency": _consistency(fully_consistent)}
        data = await self._post("/v1/permissions/bulkcheck", body)
        return data.get("pairs", []) or []

    async def write_relationships(
        self,
        writes: list[dict[str, Any]] | None = None,
        deletes: list[dict[str, Any]] | None = None,
    ) -> None:
        body: dict[str, Any] = {}
        if writes:
            body["writes"] = writes
        if deletes:
            body["deletes"] = deletes
        if not body:
            return
        await self._post("/v1/relationships/write", body)

    async def read_relationships(
        self,
        resource_type: str,
        resource_id: str | None = None,
        subject_type: str | None = None,
        subject_id: str | None = None,
    ) -> list[dict[str, Any]]:
        resource_filter: dict[str, Any] = {"resourceType": resource_type}
        if resource_id is not None:
            resource_filter["optionalResourceId"] = str(resource_id)
        body: dict[str, Any] = {
            "resourceFilter": resource_filter,
            "consistency": {"minimizeLatency": True},
        }
        if subject_type:
            subj_filter: dict[str, Any] = {"subjectType": subject_type}
            if subject_id is not None:
                subj_filter["optionalSubjectId"] = str(subject_id)
            body["optionalSubjectsFilter"] = subj_filter
        try:
            resp = await self._client.post(
                "/v1/relationships/read", json=body, headers=self._headers
            )
        except httpx.HTTPError as exc:
            raise AuthzUpstreamError(f"spicedb read failed: {exc}") from exc
        if resp.status_code >= 400:
            raise AuthzUpstreamError(f"spicedb read HTTP {resp.status_code}: {resp.text[:200]}")
        results: list[dict[str, Any]] = []
        import json

        for line in resp.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            rel = parsed.get("relationship")
            if rel:
                results.append(rel)
        return results

    async def write_schema(self, schema: str) -> None:
        await self._post("/v1/schema/write", {"schema": schema})

    async def read_schema(self) -> str:
        data = await self._post("/v1/schema/read", {})
        return data.get("schema", "")
