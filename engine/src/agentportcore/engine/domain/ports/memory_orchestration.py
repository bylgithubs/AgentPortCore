from __future__ import annotations

from typing import Any, Protocol


class MemoryOrchestrationPort(Protocol):
    """六层认知记忆系统的对外编排契约。

    编排核心（Application 层）仅依赖本协议，不直接依赖 agents.memory 的具体实现。
    具体实现由 agents.memory.port_adapter.MemoryOrchestrationAdapter 提供，
    经 application.deps 注入为 deps.memory_orchestration 单例。
    """

    @property
    def is_enabled(self) -> bool: ...

    def enable(self) -> None: ...

    def disable(self) -> None: ...

    async def get_core_memory(self, agent_slug: str) -> list[dict[str, Any]]: ...

    async def build_context(
        self,
        agent_slug: str,
        current_query: str,
        conversation_thread_id: str | None = None,
        plan: Any = None,
        uid: str | None = None,
    ) -> Any: ...

    async def active_search(
        self,
        agent_slug: str,
        query: str,
        memory_type: str = "all",
        top_k: int = 5,
        uid: str | None = None,
    ) -> list[dict[str, Any]]: ...

    async def active_update_memory(
        self,
        agent_slug: str,
        action: str,
        payload: dict[str, Any],
        uid: str | None = None,
    ) -> dict[str, Any]: ...

    async def consolidate_after_run(
        self,
        run_id: str,
        run_result: dict[str, Any],
        success: bool,
        dag_run_result: dict[str, Any] | None = None,
        uid: str | None = None,
    ) -> None: ...

    async def pre_run_boost(
        self,
        *,
        query: str,
        conversation_thread_id: str | None = None,
        system_prompt: str | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]: ...

    async def post_run_consolidation(
        self,
        *,
        run_id: str,
        run_output: str,
        conversation_thread_id: str | None = None,
        run_context: dict[str, Any] | None = None,
        agent_slug: str | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]: ...

    async def store_memory(
        self,
        *,
        content: str,
        source: str = "auto_distilled",
        agent_id: str | None = None,
        memory_type: str = "semantic",
        scope: str = "user",
        uid: str | None = None,
    ) -> str: ...
