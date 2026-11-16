from __future__ import annotations

from typing import Any

from loguru import logger


class CognitiveMemoryOrchestrator:
    """认知记忆编排器：统一入口，协调各层记忆的读写。

    职责：
    - pre_run: 检索 Core Memory + 相关记忆，注入上下文
    - post_run: 巩固记忆（蒸馏 + 过程记忆 + 情景记忆）
    - 工作记忆组装
    """

    def __init__(self, uid: str | None = None) -> None:
        self._uid = uid or "default"
        self._enabled = True

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    async def pre_run_boost(
        self,
        *,
        query: str,
        conversation_thread_id: str | None = None,
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Run 前记忆增强：检索 Core Memory + 相关记忆。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if not settings.cognitive_memory_enabled:
            return {"memory_injected": False, "chunks": [], "sources": []}

        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore
        from agentportcore.engine.agents.memory.session_memory import SessionMemoryService

        store = SemanticMemoryStore(uid=self._uid)
        core_memories = store.get_core_memories()

        from agentportcore.engine.agents.memory.retrieval import HybridRetriever

        retriever = HybridRetriever(self._uid)
        retrieved = await retriever.retrieve(query, top_k=settings.memory_retrieval_final_top_k)

        chunks: list[str] = []
        sources: list[str] = []

        for cm in core_memories:
            chunks.append(f"[Core Memory] {cm.content}")
            sources.append(cm.source)

        for r in retrieved:
            chunks.append(f"[{r.memory_type.title()}] {r.content}")
            sources.append(r.memory_type)

        session_summary = None
        if conversation_thread_id:
            session_summary = await SessionMemoryService(self._uid).get_session_summary(conversation_thread_id)
            if session_summary:
                chunks.append(f"[Session Summary] {session_summary}")
                sources.append("session_summary")

        return {
            "memory_injected": len(chunks) > 0,
            "chunks": chunks,
            "sources": sources,
            "core_memory_count": len(core_memories),
            "retrieved_count": len(retrieved),
        }

    async def post_run_consolidation(
        self,
        *,
        run_id: str,
        run_output: str,
        conversation_thread_id: str | None = None,
        run_context: dict[str, Any] | None = None,
        agent_slug: str | None = None,
    ) -> dict[str, Any]:
        """Run 后记忆巩固：写入语义/过程/情景记忆。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if not settings.cognitive_memory_enabled or not settings.memory_consolidation_enabled:
            return {"entries_added": 0, "entry_ids": []}

        from agentportcore.engine.agents.memory.episodic_store import EpisodicMemoryStore
        from agentportcore.engine.agents.memory.poisoning_guard import check_poisoning_risk
        from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        added_ids: list[str] = []
        output_preview = run_output[:2000]

        if check_poisoning_risk(output_preview).risk_level == "safe":
            semantic_store = SemanticMemoryStore(uid=self._uid)
            sid = await semantic_store.store(
                content=output_preview,
                source=f"run:{run_id}",
                tags=["auto-consolidation"],
                confidence=0.7,
                extra_metadata={"source_run": run_id, "agent_slug": agent_slug},
            )
            added_ids.append(sid)

        if run_context:
            tools_used = run_context.get("tools_used", [])
            if tools_used:
                proc_store = ProceduralMemoryStore(uid=self._uid)
                pid = await proc_store.store_sequence(
                    agent_id=run_context.get("agent_slug", agent_slug or "unknown"),
                    trigger=run_context.get("user_query", "")[:200],
                    steps=tools_used,
                    success=True,
                )
                added_ids.append(pid)

        if conversation_thread_id and settings.memory_distiller_enabled:
            try:
                epi_store = EpisodicMemoryStore(uid=self._uid)
                eid = await epi_store.store(
                    conversation_thread_id=conversation_thread_id,
                    title=f"Run {run_id[:8]}",
                    summary=output_preview,
                    agent_slug=agent_slug,
                    run_id=run_id,
                    tags=["run_consolidation"],
                    extra_metadata={"source_run": run_id},
                )
                added_ids.append(eid)
            except Exception as exc:
                logger.debug(f"episodic consolidation failed: {exc}")

        logger.info(f"memory consolidation: run={run_id}, entries_added={len(added_ids)}")
        return {"entries_added": len(added_ids), "entry_ids": added_ids}

    async def store_memory(
        self,
        *,
        content: str,
        source: str = "auto_distilled",
        agent_id: str | None = None,
        memory_type: str = "semantic",
        scope: str = "user",
    ) -> str:
        """统一记忆写入接口（供 blackboard 等外部调用）。"""
        from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        if memory_type == "procedural":
            store = ProceduralMemoryStore(uid=self._uid)
            return await store.store(content=content, trigger=source, scope=scope)

        store = SemanticMemoryStore(uid=self._uid)
        return await store.store(content=content, source=source, scope=scope)


cognitive_orchestrator = CognitiveMemoryOrchestrator()