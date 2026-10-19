from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class LangGraphExecutionRuntime:
    """ExecutionRuntimePort 实现。LangGraph StateGraph 执行。"""

    async def execute(
        self,
        graph: Any,
        initial_state: dict[str, Any],
        thread_id: str,
        checkpoint: Any | None = None,
    ) -> dict[str, Any]:
        try:
            from langgraph.graph import StateGraph

            if isinstance(graph, StateGraph):
                compiled = graph.compile()
                result = await compiled.ainvoke(
                    initial_state,
                    config={"configurable": {"thread_id": thread_id}},
                )
                return result if isinstance(result, dict) else {"result": str(result)}
        except ImportError:
            logger.warning("LangGraph not available, running in mock mode")

        return {"status": "completed", "thread_id": thread_id, "input": initial_state}

    async def stream(
        self,
        graph: Any,
        initial_state: dict[str, Any],
        thread_id: str,
        checkpoint: Any | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "start", "thread_id": thread_id, "state": initial_state}
        yield {"type": "end", "thread_id": thread_id}
