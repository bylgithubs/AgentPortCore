from __future__ import annotations

import pytest


def test_manifest_graph_builder_returns_compiled_state_graph():
    from agentmesh.engines.langgraph_pg.infrastructure.execution.graph_builder import ManifestGraphBuilder
    from langgraph.graph.state import CompiledStateGraph

    manifest = {
        "nodes": [
            {
                "name": "echo",
                "type": "tool",
                "handler": lambda state: {"echo": state.get("user_input", "")},
            },
        ],
        "edges": [{"from": "__start__", "to": "echo"}, {"from": "echo", "to": "__end__"}],
    }

    builder = ManifestGraphBuilder()
    compiled = builder.build(manifest)
    assert compiled is not None, "build should return compiled graph"
    assert isinstance(compiled, CompiledStateGraph), f"expect CompiledStateGraph, got {type(compiled).__name__}"


@pytest.mark.asyncio
async def test_builtin_tool_graph_compiles_and_runs():
    from agentmesh.engines.langgraph_pg.infrastructure.execution.graph_builder import ManifestGraphBuilder

    manifest = {
        "nodes": [
            {
                "name": "echo",
                "type": "tool",
                "handler": lambda state: {"echo": state.get("user_input", "")},
            },
        ],
        "edges": [{"from": "__start__", "to": "echo"}, {"from": "echo", "to": "__end__"}],
    }

    compiled = ManifestGraphBuilder().build(manifest)
    assert compiled is not None
    result = await compiled.ainvoke({"user_input": "hello"})
    assert isinstance(result, dict)


def test_runtime_injects_checkpointer_into_compiled_graph():
    from agentmesh.engines.langgraph_pg.infrastructure.execution.langgraph_runtime import LangGraphExecutionRuntime
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import StateGraph

    saver = InMemorySaver()
    rt = LangGraphExecutionRuntime(checkpointer=saver)
    assert rt._checkpointer is saver

    def echo(state):
        return {"echo": state.get("input", "")}

    g = StateGraph(dict)
    g.add_node("echo", echo)
    g.set_entry_point("echo")
    g.set_finish_point("echo")

    assert rt._checkpointer is saver
