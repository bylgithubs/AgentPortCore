from __future__ import annotations

import json
from typing import Any

import pytest

from agentportcore.engine.infrastructure.authz.spicedb_client import (
    PERMISSION_HAS,
    SpiceDBClient,
)


class _FakeResp:
    def __init__(self, status_code: int = 200, text: str = "", payload: dict | None = None):
        self.status_code = status_code
        self.text = text
        self._payload = payload if payload is not None else {}

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeClient:
    def __init__(self, resp: _FakeResp | None = None):
        self.calls: list[dict[str, Any]] = []
        self._resp = resp or _FakeResp(200, "")

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def post(self, url: str, json: Any = None, headers: Any = None) -> _FakeResp:
        self.calls.append({"url": url, "json": json, "headers": headers})
        return self._resp


# v1 标准关系字典: 外层带 relationship 包裹, resource/subject 用 objectType/objectId
def _rel(rtype: str, rid: str, rel: str, stype: str, sid: str) -> dict[str, Any]:
    return {
        "relationship": {
            "resource": {"objectType": rtype, "objectId": str(rid)},
            "relation": rel,
            "subject": {"object": {"objectType": stype, "objectId": str(sid)}},
        }
    }


def _bare_rel(rtype: str, rid: str, rel: str, stype: str, sid: str) -> dict[str, Any]:
    return _rel(rtype, rid, rel, stype, sid)["relationship"]


@pytest.mark.asyncio
async def test_write_relationships_uses_updates_with_operation_fields():
    fake = _FakeClient(_FakeResp(200, payload={"writtenAt": {"token": "t1"}}))
    cli = SpiceDBClient("http://x", token="k", client=fake)
    await cli.write_relationships(writes=[_rel("kb", "k1", "owner", "user", "u1")],
                                  deletes=[_rel("kb", "k2", "viewer", "user", "u1")])

    assert len(fake.calls) == 1
    body = fake.calls[0]["json"]
    assert set(body) == {"updates"}
    ops = [(u["operation"], u["relationship"]["resource"]["objectType"]) for u in body["updates"]]
    # writes → TOUCH, deletes → DELETE; 领域名 kb 经 egress 映射为 knowledge_base
    assert ops == [("OPERATION_TOUCH", "knowledge_base"), ("OPERATION_DELETE", "knowledge_base")]
    assert body["updates"][0]["relationship"]["subject"]["object"]["objectType"] == "user"


@pytest.mark.asyncio
async def test_write_relationships_empty_does_not_post():
    fake = _FakeClient()
    cli = SpiceDBClient("http://x", token="k", client=fake)
    await cli.write_relationships(writes=[], deletes=[])
    assert fake.calls == []


@pytest.mark.asyncio
async def test_read_relationships_parses_result_relationship_path_and_ingress_map():
    bare = _bare_rel("knowledge_base", "k1", "owner", "user", "u1")
    text = json.dumps({"result": {"relationship": bare}}) + "\n" + json.dumps({"result": {}}) + "\n"
    fake = _FakeClient(_FakeResp(200, text=text))
    cli = SpiceDBClient("http://x", token="k", client=fake)
    out = await cli.read_relationships("kb", subject_type="user", subject_id="u1")

    # 返回裸 relationship 对象 (无外层包裹), ingress 把 knowledge_base 还原为 kb
    assert len(out) == 1
    assert out[0]["resource"]["objectType"] == "kb"
    assert out[0]["relation"] == "owner"
    assert out[0]["subject"]["object"]["objectType"] == "user"

    body = fake.calls[0]["json"]
    assert "relationshipFilter" in body
    rf = body["relationshipFilter"]
    # egress 把请求里的 kb 转为 knowledge_base
    assert rf["resourceType"] == "knowledge_base"
    assert "optionalRelation" not in rf
    assert rf["optionalSubjectsFilter"]["subjectType"] == "user"
    assert rf["optionalSubjectsFilter"]["optionalSubjectId"] == "u1"


@pytest.mark.asyncio
async def test_read_relationships_consistency_default_and_fully_consistent():
    fake = _FakeClient(_FakeResp(200, text=""))
    cli = SpiceDBClient("http://x", token="k", client=fake)
    await cli.read_relationships("kb", subject_type="user", subject_id="u1")
    assert fake.calls[0]["json"]["consistency"] == {"minimizeLatency": True}

    await cli.read_relationships("kb", subject_type="user", subject_id="u1", fully_consistent=True)
    assert fake.calls[1]["json"]["consistency"] == {"fullyConsistent": True}


@pytest.mark.asyncio
async def test_check_maps_kb_type_egress_and_returns_permissionship():
    fake = _FakeClient(_FakeResp(200, payload={"permissionship": PERMISSION_HAS}))
    cli = SpiceDBClient("http://x", token="k", client=fake)
    res = await cli.check("kb", "k1", "read", "user", "u1")
    assert res == PERMISSION_HAS
    body = fake.calls[0]["json"]
    assert body["resource"]["objectType"] == "knowledge_base"
    assert body["resource"]["objectId"] == "k1"
    assert body["subject"]["object"]["objectType"] == "user"