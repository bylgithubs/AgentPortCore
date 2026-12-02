from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

AGENT_MEMORY_POLICY_HINT = """你有长期记忆能力，可读写个人/会话/Agent 记忆。
记忆分四类：
- semantic：事实、偏好、约束（带有效期）
- episodic：过往任务事件（诉求+过程+结果）
- procedural：可复用执行套路（trigger→steps）
- core：不可变最高优先级核心记忆

检索时机：
- 收到新任务时先 memory_search
- 遇到未见过的实体/场景时主动 memory_search
- 任务完成后，如有可复用经验，用 memory_update 写入

写入约束：
- 不得写入密码、密钥、个人敏感信息
- 不得写入与当前任务无关的内容
- 不确定真实性时 confidence < 0.5
"""


AGENT_MEMORY_POLICY: dict[str, list[str]] = {
    "default": ["session", "semantic"],
    "planner": ["session", "procedural", "semantic"],
    "executor": ["session", "procedural"],
    "coder": ["session", "episodic", "procedural"],
    "analyst": ["session", "semantic", "episodic"],
}


class CognitiveMemoryOrchestrator:
    """认知记忆编排器：统一入口，协调各层记忆的读写。

    对外暴露两套 API：
    - 新 API（文档规范）：get_core_memory / build_context / active_search /
      active_update_memory / consolidate_after_run
    - 兼容 API（旧调用方）：pre_run_boost / post_run_consolidation / store_memory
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

    async def get_core_memory(self, agent_slug: str) -> list[dict[str, Any]]:
        """获取 Agent 的 Core Memory（最高优先级，注入 system prompt）。"""
        from agentportcore.engine.config.settings import get_settings

        settings = get_settings()
        if not settings.memory_core_enabled:
            return []

        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        store = SemanticMemoryStore(uid=self._uid)
        try:
            cores = await store.get_core_memory(agent_slug=agent_slug)
            max_entries = settings.memory_core_max_entries
            cores = cores[:max_entries]
            return [
                {
                    "id": c.id,
                    "content": c.content,
                    "source": c.source,
                    "priority": c.core_priority,
                    "entity": c.entity,
                }
                for c in cores
            ]
        except Exception as exc:
            logger.debug(f"get_core_memory failed: {exc}")
            return []

    async def build_context(
        self,
        agent_slug: str,
        current_query: str,
        conversation_thread_id: str | None = None,
        plan: Any = None,
        uid: str | None = None,
    ) -> Any:
        """构建工作记忆上下文：按 Agent 策略检索 + 组装为 WorkingMemory。"""
        from agentportcore.engine.agents.memory.retrieval import HybridRetriever
        from agentportcore.engine.agents.memory.session_memory import SessionMemoryService
        from agentportcore.engine.agents.memory.working_memory import WorkingMemory, WorkingMemoryAssembler
        from agentportcore.engine.config.settings import get_settings

        _uid = uid or self._uid
        settings = get_settings()
        wm = WorkingMemory(current_query=current_query, pending_plan=plan)

        if not settings.cognitive_memory_enabled:
            return wm

        policy = AGENT_MEMORY_POLICY.get(agent_slug, AGENT_MEMORY_POLICY["default"])

        try:
            memory_types = [t for t in ["semantic", "episodic", "procedural"] if t in policy]
            if memory_types:
                retriever = HybridRetriever(_uid)
                results = await retriever.retrieve(
                    current_query,
                    memory_types=memory_types,
                    top_k=settings.memory_retrieval_final_top_k,
                )
                for r in results:
                    frag = {"id": r.id, "content": r.content, "memory_type": r.memory_type, "score": r.score}
                    wm.recalled_fragments.append(frag)
                    if r.memory_type == "semantic":
                        wm.semantic_materials.append(frag)
                    elif r.memory_type == "episodic":
                        wm.episodic_materials.append(frag)
                    elif r.memory_type == "procedural":
                        wm.procedural_materials.append(frag)

            if "session" in policy and conversation_thread_id:
                try:
                    wm.session_summary = await SessionMemoryService(_uid).get_session_summary(
                        conversation_thread_id
                    )
                except Exception as exc:
                    logger.debug(f"session summary fetch failed: {exc}")

                try:
                    recent = await SessionMemoryService(_uid).get_recent_messages(
                        conversation_thread_id,
                        limit=settings.memory_session_recent_window,
                    )
                    wm.session_recent_messages = recent
                except Exception as exc:
                    logger.debug(f"recent messages fetch failed: {exc}")

            assembler = WorkingMemoryAssembler(token_budget=settings.memory_working_token_budget)
            wm = await assembler.assemble(
                current_query=current_query,
                pending_plan=plan,
                episodic=wm.episodic_materials,
                semantic=wm.semantic_materials,
                procedural=wm.procedural_materials,
                session_summary=wm.session_summary,
                recent_messages=wm.session_recent_messages,
                recalled_fragments=wm.recalled_fragments,
            )

            try:
                from agentportcore.engine.agents.memory.quality_service import memory_quality_service

                used_ids = {f.get("id") for f in wm.recalled_fragments if f.get("id")}
                for frag in wm.recalled_fragments:
                    fid = frag.get("id")
                    if not fid:
                        continue
                    mem_type = frag.get("memory_type", "semantic")
                    if fid in used_ids:
                        asyncio.create_task(
                            memory_quality_service.on_memory_used(fid, memory_type=mem_type)
                        )
            except Exception as q_exc:
                logger.debug(f"quality feedback failed: {q_exc}")
        except Exception as exc:
            logger.debug(f"build_context failed: {exc}")

        return wm

    async def active_search(
        self,
        agent_slug: str,
        query: str,
        memory_type: str = "all",
        top_k: int = 5,
        uid: str | None = None,
    ) -> list[dict[str, Any]]:
        """Agent 主动检索记忆。"""
        from agentportcore.engine.agents.memory.retrieval import HybridRetriever

        _uid = uid or self._uid
        retriever = HybridRetriever(_uid)
        types = None if memory_type == "all" else [memory_type]
        results = await retriever.retrieve(query, memory_types=types, top_k=top_k)

        try:
            from agentportcore.engine.agents.memory.quality_service import memory_quality_service

            for r in results:
                asyncio.create_task(
                    memory_quality_service.on_memory_used(r.id, memory_type=r.memory_type)
                )
        except Exception as q_exc:
            logger.debug(f"active_search quality feedback failed: {q_exc}")

        return [
            {
                "id": r.id,
                "content": r.content,
                "score": r.score,
                "memory_type": r.memory_type,
            }
            for r in results
        ]

    async def active_update_memory(
        self,
        agent_slug: str,
        action: str,
        payload: dict[str, Any],
        uid: str | None = None,
    ) -> dict[str, Any]:
        """Agent 主动写入记忆。

        action: create_semantic | create_procedural | create_episodic |
                update | archive | delete
        """
        from agentportcore.engine.agents.memory.episodic_store import EpisodicMemoryStore
        from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        _uid = uid or self._uid

        try:
            from agentportcore.engine.planning.execution_service import ExecutionService

            _sanitize = ExecutionService.sanitize_pii
        except Exception:
            def _sanitize(x):
                return x

        if action == "create_semantic":
            store = SemanticMemoryStore(uid=_uid)
            mid = await store.store(
                content=_sanitize(payload.get("content", "")),
                source=payload.get("source", "agent_tool"),
                entity=payload.get("entity"),
                scope=payload.get("scope", "user"),
                confidence=payload.get("confidence", 0.7),
                tags=payload.get("tags", []),
                agent_slug=agent_slug,
            )
            return {"memory_id": mid, "memory_type": "semantic"}

        if action == "create_procedural":
            store = ProceduralMemoryStore(uid=_uid)
            mid = await store.store(
                content=_sanitize(payload.get("content", "")),
                trigger=payload.get("trigger", ""),
                scope=payload.get("scope", "agent"),
                agent_slug=agent_slug,
            )
            return {"memory_id": mid, "memory_type": "procedural"}

        if action == "create_episodic":
            store = EpisodicMemoryStore(uid=_uid)
            mid = await store.store(
                title=_sanitize(payload.get("title", "")),
                content=_sanitize(payload.get("content", "")),
                scene_tags=payload.get("scene_tags", []),
                outcome=payload.get("outcome"),
                source_thread_id=payload.get("source_thread_id"),
                agent_slug=agent_slug,
            )
            return {"memory_id": mid, "memory_type": "episodic"}

        if action == "archive":
            store = SemanticMemoryStore(uid=_uid)
            await store.archive(payload.get("memory_id", ""))
            return {"memory_id": payload.get("memory_id"), "action": "archived"}

        return {"error": f"unknown action: {action}"}

    async def consolidate_after_run(
        self,
        run_id: str,
        run_result: dict[str, Any],
        success: bool,
        dag_run_result: dict[str, Any] | None = None,
        uid: str | None = None,
    ) -> None:
        """Run 结束后记忆巩固：蒸馏 + 写入 + 质量更新 + DAG 过程记忆蒸馏。"""
        from agentportcore.engine.config.settings import get_settings

        _uid = uid or self._uid
        settings = get_settings()
        if not settings.cognitive_memory_enabled or not settings.memory_consolidation_enabled:
            return

        try:
            from agentportcore.engine.agents.memory.distiller import memory_distiller

            conversation = run_result.get("conversation", [])
            agent_slug = run_result.get("agent_slug")

            distilled = await memory_distiller.distill(
                conversation=conversation,
                run_id=run_id,
                agent_slug=agent_slug,
            )

            for mem in distilled:
                try:
                    await self._persist_distilled(mem, agent_slug=agent_slug, run_id=run_id, uid=_uid)
                except Exception as exc:
                    logger.debug(f"persist distilled memory failed: {exc}")

            if dag_run_result:
                try:
                    from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore

                    procedural = ProceduralMemoryStore(uid=_uid)
                    dag_run_result["success"] = success
                    await procedural.distill_from_dag(dag_run_result)
                    logger.info(f"procedural memory distilled from dag: run={run_id}, success={success}")
                except Exception as exc:
                    logger.debug(f"distill_from_dag failed: {exc}")

            if success:
                logger.info(f"consolidate_after_run success: run={run_id}, distilled={len(distilled)}")
        except Exception as exc:
            logger.debug(f"consolidate_after_run failed: {exc}")

    async def _persist_distilled(
        self,
        mem: dict[str, Any],
        *,
        agent_slug: str | None,
        run_id: str | None,
        uid: str | None = None,
    ) -> None:
        from agentportcore.engine.agents.memory.episodic_store import EpisodicMemoryStore
        from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        _uid = uid or self._uid
        mtype = mem.get("memory_type", "semantic")

        try:
            from agentportcore.engine.planning.execution_service import ExecutionService

            content = ExecutionService.sanitize_pii(mem.get("content", ""))
            title = ExecutionService.sanitize_pii(mem.get("title", "")) if mem.get("title") else ""
        except Exception:
            content = mem.get("content", "")
            title = mem.get("title", "")

        if mtype == "semantic":
            store = SemanticMemoryStore(uid=_uid)
            await store.store(
                content=content,
                source=f"distiller:{run_id}" if run_id else "distiller",
                entity=mem.get("entity"),
                scope=mem.get("scope", "user"),
                confidence=mem.get("confidence", 0.6),
                agent_slug=agent_slug,
            )
        elif mtype == "procedural":
            store = ProceduralMemoryStore(uid=_uid)
            await store.store(
                content=content,
                trigger=mem.get("trigger", ""),
                scope=mem.get("scope", "agent"),
                agent_slug=agent_slug,
            )
        elif mtype == "episodic":
            store = EpisodicMemoryStore(uid=_uid)
            await store.store(
                title=title,
                content=content,
                scene_tags=mem.get("scene_tags", []),
                outcome=mem.get("outcome"),
                agent_slug=agent_slug,
            )

    async def pre_run_boost(
        self,
        *,
        query: str,
        conversation_thread_id: str | None = None,
        system_prompt: str | None = None,
        uid: str | None = None,
    ) -> dict[str, Any]:
        """Run 前记忆增强（兼容旧 API）：检索 Core Memory + 相关记忆。"""
        from agentportcore.engine.config.settings import get_settings

        _uid = uid or self._uid
        settings = get_settings()
        if not settings.cognitive_memory_enabled:
            return {"memory_injected": False, "chunks": [], "sources": []}

        from agentportcore.engine.agents.memory.retrieval import HybridRetriever
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore
        from agentportcore.engine.agents.memory.session_memory import SessionMemoryService

        store = SemanticMemoryStore(uid=_uid)
        core_memories = await store.get_core_memory()

        retriever = HybridRetriever(_uid)
        retrieved = await retriever.retrieve(query, top_k=settings.memory_retrieval_final_top_k)

        chunks: list[str] = []
        sources: list[str] = []

        for cm in core_memories:
            chunks.append(f"[Core Memory] {cm.content}")
            sources.append(cm.source or "core")

        for r in retrieved:
            chunks.append(f"[{r.memory_type.title()}] {r.content}")
            sources.append(r.memory_type)

        session_summary = None
        if conversation_thread_id:
            try:
                session_summary = await SessionMemoryService(_uid).get_session_summary(conversation_thread_id)
            except Exception as exc:
                logger.debug(f"session summary failed: {exc}")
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
        uid: str | None = None,
    ) -> dict[str, Any]:
        """Run 后记忆巩固（兼容旧 API）。"""
        from agentportcore.engine.config.settings import get_settings

        _uid = uid or self._uid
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
            semantic_store = SemanticMemoryStore(uid=_uid)
            sid = await semantic_store.store(
                content=output_preview,
                source=f"run:{run_id}",
                tags=["auto-consolidation"],
                confidence=0.7,
                agent_slug=agent_slug,
                extra_metadata={"source_run": run_id, "agent_slug": agent_slug},
            )
            added_ids.append(sid)

        if run_context:
            tools_used = run_context.get("tools_used", [])
            if tools_used:
                proc_store = ProceduralMemoryStore(uid=_uid)
                pid = await proc_store.store_sequence(
                    agent_id=run_context.get("agent_slug", agent_slug or "unknown"),
                    trigger=run_context.get("user_query", "")[:200],
                    steps=tools_used,
                    success=True,
                )
                added_ids.append(pid)

        if conversation_thread_id and settings.memory_distiller_enabled:
            try:
                epi_store = EpisodicMemoryStore(uid=_uid)
                eid = await epi_store.store(
                    title=f"Run {run_id[:8]}",
                    content=output_preview,
                    agent_slug=agent_slug,
                    source_thread_id=conversation_thread_id,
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
        uid: str | None = None,
    ) -> str:
        """统一记忆写入接口（兼容旧 API，供 blackboard 等外部调用）。"""
        from agentportcore.engine.agents.memory.procedural_store import ProceduralMemoryStore
        from agentportcore.engine.agents.memory.semantic_store import SemanticMemoryStore

        _uid = uid or self._uid
        if memory_type == "procedural":
            store = ProceduralMemoryStore(uid=_uid)
            return await store.store(content=content, trigger=source, scope=scope)

        store = SemanticMemoryStore(uid=_uid)
        return await store.store(content=content, source=source, scope=scope, agent_slug=agent_id)


cognitive_orchestrator = CognitiveMemoryOrchestrator()
