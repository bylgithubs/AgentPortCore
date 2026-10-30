import json
import pytest
from unittest.mock import AsyncMock
from agentportcore.engine.application import deps
from agentportcore.engine.application.use_cases.llm_replan import replan_dag, ReplanResult


def _basic_nodes():
    return [
        {"node_id": "n1", "agent_slug": "a1", "depends_on": []},
        {"node_id": "n2", "agent_slug": "a2", "depends_on": ["n1"]},
        {"node_id": "n3", "agent_slug": "a3", "depends_on": ["n2"]},
    ]


def _fake_response(text: str):
    r = type("FakeResp", (), {})()
    r.content = text
    return r


@pytest.mark.asyncio
async def test_llm_replan_returns_non_json_text(monkeypatch):
    gateway = AsyncMock()
    gateway.chat = AsyncMock(return_value=_fake_response("Sorry, I can't help with that."))
    monkeypatch.setattr(deps, "llm_gateway", gateway)

    result = await replan_dag(
        original_nodes=_basic_nodes(),
        completed_results={"n1": "ok"},
        failed_node_id="n2",
        failed_error="timeout",
    )
    assert isinstance(result, ReplanResult)
    assert result.success is False
    assert "json_parse_error" in result.reason
    assert result.new_nodes == []
    assert result.new_waves == []


@pytest.mark.asyncio
async def test_llm_replan_returns_missing_nodes_key(monkeypatch):
    gateway = AsyncMock()
    gateway.chat = AsyncMock(return_value=_fake_response(json.dumps({"waves": [["n1"]]})))
    monkeypatch.setattr(deps, "llm_gateway", gateway)

    result = await replan_dag(
        original_nodes=_basic_nodes(),
        completed_results={"n1": "ok"},
        failed_node_id="n2",
        failed_error="timeout",
    )
    assert result.success is True
    assert result.new_nodes == []
    assert result.reason == "llm_replan_success"


@pytest.mark.asyncio
async def test_llm_replan_network_exception(monkeypatch):
    gateway = AsyncMock()
    gateway.chat = AsyncMock(side_effect=ConnectionError("LLM endpoint unreachable"))
    monkeypatch.setattr(deps, "llm_gateway", gateway)

    result = await replan_dag(
        original_nodes=_basic_nodes(),
        completed_results={"n1": "ok"},
        failed_node_id="n2",
        failed_error="timeout",
    )
    assert result.success is False
    assert result.reason.startswith("replan_failed:")
    assert "LLM endpoint unreachable" in result.reason


@pytest.mark.asyncio
async def test_llm_replan_valid_json_with_markdown_code_block(monkeypatch):
    valid = {"nodes": [{"node_id": "n1", "depends_on": []}], "waves": [["n1"]]}
    gateway = AsyncMock()
    gateway.chat = AsyncMock(return_value=_fake_response(f"```json\n{json.dumps(valid)}\n```"))
    monkeypatch.setattr(deps, "llm_gateway", gateway)

    result = await replan_dag(
        original_nodes=_basic_nodes(),
        completed_results={},
        failed_node_id="n1",
        failed_error="oops",
    )
    assert result.success is True
    assert len(result.new_nodes) == 1
    assert result.new_nodes[0].get("depends_on") == []


@pytest.mark.asyncio
async def test_llm_replan_nodes_missing_depends_on_gets_default(monkeypatch):
    valid = {"nodes": [{"node_id": "n1"}], "waves": [["n1"]]}
    gateway = AsyncMock()
    gateway.chat = AsyncMock(return_value=_fake_response(json.dumps(valid)))
    monkeypatch.setattr(deps, "llm_gateway", gateway)

    result = await replan_dag(
        original_nodes=_basic_nodes(),
        completed_results={},
        failed_node_id="n1",
        failed_error="oops",
    )
    assert result.success is True
    assert result.new_nodes[0].get("depends_on") == []