from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.memory.orchestrator import cognitive_orchestrator
from agentportcore.engine.agents.memory.poisoning_guard import check_poisoning_risk
from loguru import logger


async def pre_run_memory_boost(
    run_id: str,
    query: str,
    memory_scope: str = "semantic",
    uid: str | None = None,
) -> dict[str, Any]:
    result = await cognitive_orchestrator.pre_run_boost(query=query, uid=uid)
    safe_chunks = []
    for chunk in result.get("chunks", []):
        if check_poisoning_risk(chunk).risk_level == "safe":
            safe_chunks.append(chunk)
        else:
            logger.warning(f"memory poisoning detected, skipping chunk in run={run_id}")
    return {
        "memory_injected": len(safe_chunks) > 0,
        "chunks": safe_chunks,
        "sources": result.get("sources", []),
        "total_entries": len(safe_chunks),
    }


async def post_run_memory_consolidation(
    run_id: str,
    run_output: str,
    run_context: dict[str, Any] | None = None,
    memory_scope: str = "semantic",
    uid: str | None = None,
) -> dict[str, Any]:
    return await cognitive_orchestrator.post_run_consolidation(
        run_id=run_id,
        run_output=run_output,
        run_context=run_context,
        agent_slug=(run_context or {}).get("agent_slug") if run_context else None,
        uid=uid,
    )


class MemoryAutoOrchestrator:
    """记忆自动编排器（向后兼容门面，实际委托给 CognitiveMemoryOrchestrator）。"""

    def __init__(self) -> None:
        self._orchestrator = cognitive_orchestrator

    def enable(self) -> None:
        self._orchestrator.enable()

    def disable(self) -> None:
        self._orchestrator.disable()

    @property
    def is_enabled(self) -> bool:
        return self._orchestrator.is_enabled

    async def store_memory(
        self,
        *,
        content: str,
        source: str = "auto_distilled",
        agent_id: str | None = None,
        uid: str | None = None,
    ) -> str:
        return await self._orchestrator.store_memory(
            content=content,
            source=source,
            agent_id=agent_id,
            uid=uid,
        )


memory_orchestrator = MemoryAutoOrchestrator()