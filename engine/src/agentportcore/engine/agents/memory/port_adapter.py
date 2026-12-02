from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.ports.memory_orchestration import MemoryOrchestrationPort


class MemoryOrchestrationAdapter:
    """MemoryOrchestrationPort 的默认实现 — 委托给 CognitiveMemoryOrchestrator 单例。

    本文件是全仓唯一允许直接 import agents.memory.orchestrator 的位置；
    Application / Infrastructure 层一律通过 deps.memory_orchestration 访问本适配器。
    """

    def __init__(self) -> None:
        from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator

        self._impl = cognitive_orchestrator

    @property
    def is_enabled(self) -> bool:
        return self._impl.is_enabled

    def enable(self) -> None:
        self._impl.enable()

    def disable(self) -> None:
        self._impl.disable()

    async def get_core_memory(self, agent_slug: str) -> list[dict[str, Any]]:
        return await self._impl.get_core_memory(agent_slug)

    async def build_context(
        self,
        agent_slug: str,
        current_query: str,
        conversation_thread_id: str | None = None,
        plan: Any = None,
        uid: str | None = None,
    ) -> Any:
        return await self._impl.build_context(
            agent_slug=agent_slug,
            current_query=current_query,
            conversation_thread_id=conversation_thread_id,
            plan=plan,
            uid=uid,
        )

    async def active_search(
        self,
        agent_slug: str,
        query: str,
        memory_type: str = "all",
        top_k: int = 5,
        uid: str | None = None,
    ) -> list[dict[str, Any]]:
        return await self._impl.active_search(
            agent_slug=agent_slug,
            query=query,
            memory_type=memory_type,
            top_k=top_k,
            uid=uid,
        )

    async def active_update_memory(
        self,
        agent_slug: str,
        action: str,
        payload: dict[str, Any],
        uid: str | None = None,
    ) -> dict[str, Any]:
        return await self._impl.active_update_memory(
            agent_slug=agent_slug,
            action=action,
            payload=payload,
            uid=uid,
        )

    async def consolidate_after_run(
        self,
        run_id: str,
        run_result: dict[str, Any],
        success: bool,
        dag_run_result: dict[str, Any] | None = None,
        uid: str | None = None,
    ) -> None:
        await self._impl.consolidate_after_run(
            run_id=run_id,
            run_result=run_result,
            success=success,
            dag_run_result=dag_run_result,
            uid=uid,
        )

    async def pre_run_boost(
        self,
        *,
        query: str,
        conversation_thread_id: str | None = None,
        system_prompt: str | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]:
        return await self._impl.pre_run_boost(
            query=query,
            conversation_thread_id=conversation_thread_id,
            system_prompt=system_prompt,
            uid=uid,
        )

    async def post_run_consolidation(
        self,
        *,
        run_id: str,
        run_output: str,
        conversation_thread_id: str | None = None,
        run_context: dict[str, Any] | None = None,
        agent_slug: str | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]:
        return await self._impl.post_run_consolidation(
            run_id=run_id,
            run_output=run_output,
            conversation_thread_id=conversation_thread_id,
            run_context=run_context,
            agent_slug=agent_slug,
            uid=uid,
        )

    async def store_memory(
        self,
        *,
        content: str,
        source: str = "auto_distilled",
        agent_id: str | None = None,
        memory_type: str = "semantic",
        scope: str = "user",
        uid: str | None = None,
    ) -> str:
        return await self._impl.store_memory(
            content=content,
            source=source,
            agent_id=agent_id,
            memory_type=memory_type,
            scope=scope,
            uid=uid,
        )


_memory_orchestration_adapter: MemoryOrchestrationPort | None = None


def get_memory_orchestration_adapter() -> MemoryOrchestrationPort:
    global _memory_orchestration_adapter
    if _memory_orchestration_adapter is None:
        _memory_orchestration_adapter = MemoryOrchestrationAdapter()
    return _memory_orchestration_adapter


memory_orchestration_adapter = MemoryOrchestrationAdapter()
