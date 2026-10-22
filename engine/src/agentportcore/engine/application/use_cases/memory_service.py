from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.memory.poisoning_guard import check_poisoning_risk
from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore
from loguru import logger


async def pre_run_memory_boost(run_id: str, query: str, memory_scope: str = "semantic") -> dict[str, Any]:
    store = SemanticMemoryStore()

    results = await store.retrieve(query, top_k=5)
    safe_results = []
    for entry in results:
        if check_poisoning_risk(entry.content).risk_level == "safe":
            safe_results.append(entry)
        else:
            logger.warning(f"memory poisoning detected, skipping entry: {entry.id}")

    context_chunks = [f"[记忆-{i + 1}]: {e.content[:300]}" for i, e in enumerate(safe_results)]
    return {
        "memory_injected": len(context_chunks) > 0,
        "chunks": context_chunks,
        "sources": [e.source for e in safe_results],
        "total_entries": len(store.get_all()),
    }


async def post_run_memory_consolidation(
    run_id: str,
    run_output: str,
    run_context: dict[str, Any] | None = None,
    memory_scope: str = "semantic",
) -> dict[str, Any]:
    output_preview = run_output[:2000]
    store = SemanticMemoryStore()
    proc = ProceduralMemoryStore()

    added_entries: list[str] = []

    if memory_scope in ("semantic", "both") and check_poisoning_risk(output_preview).risk_level == "safe":
        entry_id = await store.store(
            content=output_preview,
            source=f"run:{run_id}",
            tags=["agentportcore", "auto-consolidation"],
            confidence=0.7,
        )
        added_entries.append(entry_id)

    if memory_scope in ("procedural", "both") and run_context:
        tools_used = run_context.get("tools_used", [])
        if tools_used:
            proc_id = await proc.store_sequence(
                agent_id=run_context.get("agent_slug", "unknown"),
                trigger=run_context.get("user_query", "")[:200],
                steps=tools_used,
                success=True,
            )
            added_entries.append(proc_id)

    logger.info(f"memory consolidation: run={run_id}, scope={memory_scope}, entries_added={len(added_entries)}")
    return {"entries_added": len(added_entries), "entry_ids": added_entries}


class MemoryAutoOrchestrator:
    """Middleware 级别的记忆自动编排器

    写入时机：每次 Run 完成后自动提炼关键信息
    读取时机：Run 开始前根据 query 检索相关记忆注入上下文
    安全：poisoning_guard 在写入前做一致性校验
    """

    def __init__(self) -> None:
        self._enabled = True

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    @property
    def is_enabled(self) -> bool:
        return self._enabled


memory_orchestrator = MemoryAutoOrchestrator()
