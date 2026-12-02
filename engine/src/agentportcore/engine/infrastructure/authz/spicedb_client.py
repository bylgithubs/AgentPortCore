from __future__ import annotations

from typing import Any

import httpx

from .errors import AuthzUpstreamError
from .schema import from_spicedb_type, to_spicedb_type

PERMISSION_HAS = "PERMISSIONSHIP_HAS_PERMISSION"
PERMISSION_NO = "PERMISSIONSHIP_NO_PERMISSION"


def _obj(obj_type: str, obj_id: str) -> dict[str, str]:
    return {"objectType": obj_type, "objectId": str(obj_id)}


def _subject(obj_type: str, obj_id: str, optional_relation: str = "") -> dict[str, Any]:
    subj: dict[str, Any] = {"object": _obj(obj_type, obj_id)}
    if optional_relation:
        subj["optionalRelation"] = optional_relation
    return subj


def _map_egress(obj: Any) -> Any:
    """递归把发往 SpiceDB 的请求体中的领域类型名转为 SpiceDB 类型名."""
    if isinstance(obj, dict):
        return {
            k: (
                to_spicedb_type(v)
                if k in ("objectType", "resourceType", "subjectType") and isinstance(v, str)
                else _map_egress(v)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_map_egress(x) for x in obj]
    return obj


def _map_ingress(obj: Any) -> Any:
    """递归把从 SpiceDB 读回的类型名还原为领域类型名."""
    if isinstance(obj, dict):
        return {
            k: (
                from_spicedb_type(v)
                if k in ("objectType", "resourceType", "subjectType") and isinstance(v, str)
                else _map_ingress(v)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_map_ingress(x) for x in obj]
    return obj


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
        # 最近一次写操作返回的 ZedToken, 用于 at-least-as-fresh 读一致性 (写后读可见)
        self._last_zookie: str | None = None

    async def aclose(self) -> None:
        if self._owned:
            await self._client.aclose()

    def _consistency(self, fully: bool) -> dict[str, Any]:
        if fully:
            return {"fullyConsistent": True}
        if self._last_zookie:
            return {"atLeastAsFresh": {"token": self._last_zookie}}
        return {"minimizeLatency": True}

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
        subject_relation: str = "",
        fully_consistent: bool = False,
    ) -> str:
        body = {
            "resource": _obj(resource_type, resource_id),
            "permission": permission,
            "subject": _subject(subject_type, subject_id, subject_relation),
            "consistency": self._consistency(fully_consistent),
        }
        data = await self._post("/v1/permissions/check", _map_egress(body))
        return data.get("permissionship", PERMISSION_NO)

    async def bulk_check(
        self,
        items: list[dict[str, Any]],
        *,
        fully_consistent: bool = False,
    ) -> list[dict[str, Any]]:
        body = {"items": items, "consistency": self._consistency(fully_consistent)}
        data = await self._post("/v1/permissions/bulkcheck", _map_egress(body))
        return data.get("pairs", []) or []

    async def write_relationships(
        self,
        writes: list[dict[str, Any]] | None = None,
        deletes: list[dict[str, Any]] | None = None,
    ) -> None:
        updates: list[dict[str, Any]] = []
        for item in writes or []:
            updates.append({"operation": "OPERATION_TOUCH", **item})
        for item in deletes or []:
            updates.append({"operation": "OPERATION_DELETE", **item})
        if not updates:
            return
        resp = await self._post("/v1/relationships/write", _map_egress({"updates": updates}))
        token = (resp.get("writtenAt") or {}).get("token")
        if token:
            self._last_zookie = token

    async def read_relationships(
        self,
        resource_type: str,
        resource_id: str | None = None,
        subject_type: str | None = None,
        subject_id: str | None = None,
        *,
        fully_consistent: bool = False,
    ) -> list[dict[str, Any]]:
        rel_filter: dict[str, Any] = {"resourceType": resource_type}
        if resource_id is not None:
            rel_filter["optionalResourceId"] = str(resource_id)
        if subject_type:
            subj_filter: dict[str, Any] = {"subjectType": subject_type}
            if subject_id is not None:
                subj_filter["optionalSubjectId"] = str(subject_id)
            rel_filter["optionalSubjectsFilter"] = subj_filter
        body: dict[str, Any] = {
            "relationshipFilter": rel_filter,
            "consistency": self._consistency(fully_consistent),
        }
        try:
            resp = await self._client.post(
                "/v1/relationships/read", json=_map_egress(body), headers=self._headers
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
            rel = (parsed.get("result") or {}).get("relationship")
            if rel:
                results.append(_map_ingress(rel))
        return results

    async def write_schema(self, schema: str) -> None:
        await self._post("/v1/schema/write", {"schema": schema})

    async def read_schema(self) -> str:
        data = await self._post("/v1/schema/read", {})
        return data.get("schema", "")
