from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class LangGraphExecutionRuntime:
    """ExecutionRuntimePort 实现。LangGraph StateGraph 执行。

    checkpointer 注入 LangGraph StateGraph.compile() → LangGraph 原生自动 checkpoint：
    - 执行结束自动 save state snapshot
    - ainvoke 时按 thread_id 自动 load 上次 checkpoint（多轮会话/断点恢复）
    """

    def __init__(self, checkpointer: Any | None = None):
        self._checkpointer = checkpointer

    def set_checkpointer(self, checkpointer: Any) -> None:
        self._checkpointer = checkpointer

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
                compile_kwargs: dict[str, Any] = {}
                if self._checkpointer is not None:
                    compile_kwargs["checkpointer"] = self._checkpointer

                compiled = graph.compile(**compile_kwargs)

                config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}

                if checkpoint is not None:
                    checkpoint_id = (
                        checkpoint.get("id")
                        if isinstance(checkpoint, dict)
                        else getattr(checkpoint, "id", None)
                    )
                    if checkpoint_id:
                        config["configurable"]["checkpoint_id"] = checkpoint_id
                        logger.debug(f"Resuming from checkpoint {checkpoint_id} for thread {thread_id}")

                result = await compiled.ainvoke(initial_state, config=config)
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

        try:
            from langgraph.graph import StateGraph

            if isinstance(graph, StateGraph):
                compile_kwargs: dict[str, Any] = {}
                if self._checkpointer is not None:
                    compile_kwargs["checkpointer"] = self._checkpointer

                compiled = graph.compile(**compile_kwargs)

                config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
                if checkpoint is not None:
                    checkpoint_id = (
                        checkpoint.get("id")
                        if isinstance(checkpoint, dict)
                        else getattr(checkpoint, "id", None)
                    )
                    if checkpoint_id:
                        config["configurable"]["checkpoint_id"] = checkpoint_id

                async for chunk in compiled.astream_events(initial_state, config=config, version="v2"):
                    yield chunk
        except ImportError:
            logger.warning("LangGraph not available, streaming in mock mode")

        yield {"type": "end", "thread_id": thread_id}
