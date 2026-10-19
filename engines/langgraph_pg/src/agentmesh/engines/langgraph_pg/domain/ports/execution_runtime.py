from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@runtime_checkable
class ExecutionRuntimePort(Protocol):
    """执行引擎抽象（LangGraph / AutoGen 可替换）。"""

    async def execute(
        self,
        graph: Any,
        initial_state: dict[str, Any],
        thread_id: str,
        checkpoint: Any | None = None,
    ) -> dict[str, Any]: ...

    async def stream(
        self,
        graph: Any,
        initial_state: dict[str, Any],
        thread_id: str,
        checkpoint: Any | None = None,
    ) -> AsyncIterator[dict[str, Any]]: ...
