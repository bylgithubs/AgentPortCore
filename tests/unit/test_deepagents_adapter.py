import asyncio
from agentmesh.contracts.run import RunRequest
from agentmesh.engines.deepagents.infrastructure.engine_adapter.deepagents_adapter import DeepAgentsAdapter


def test_adapter_create_run_stores_in_memory():
    from agentmesh.engines.deepagents.infrastructure.engine_adapter.deepagents_adapter import _in_memory_runs
    _in_memory_runs.clear()
    adapter = DeepAgentsAdapter()

    async def _t():
        req = RunRequest(
            conversation_thread_id="t-test-001",
            uid="u-test",
            agent_slug="simple-chat",
            input={"message": "hello"},
        )
        resp = await adapter.create_run(req)
        assert resp.status == "queued"
        assert resp.conversation_thread_id == "t-test-001"
        run_id = resp.id

        got = await adapter.get_run(run_id)
        assert got.id == run_id
        return True

    assert asyncio.run(_t())


def test_adapter_list_runs():
    from agentmesh.engines.deepagents.infrastructure.engine_adapter.deepagents_adapter import _in_memory_runs
    _in_memory_runs.clear()
    adapter = DeepAgentsAdapter()

    async def _t():
        for m in ("a", "b"):
            await adapter.create_run(RunRequest(
                conversation_thread_id="t-list-001",
                uid="u",
                agent_slug="simple-chat",
                input={"message": m},
            ))
        runs = await adapter.list_runs(thread_id="t-list-001")
        assert len(runs) == 2
        return True

    assert asyncio.run(_t())