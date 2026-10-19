import pytest
from agentmesh.contracts.run import RunRequest


def test_run_request_defaults():
    req = RunRequest(
        conversation_thread_id="t1",
        uid="u1",
        agent_slug="chatbot",
        input={"message": "hi"},
    )
    assert req.engine_slug is None
    assert req.conversation_thread_id == "t1"
    assert req.input["message"] == "hi"


def test_run_request_engine_slug():
    req = RunRequest(
        conversation_thread_id="t1",
        uid="u1",
        agent_slug="chatbot",
        engine_slug="deepagents",
        input={"message": "hi"},
    )
    assert req.engine_slug == "deepagents"