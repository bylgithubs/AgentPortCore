"""ProductB_Facade - Knowledge QA product static orchestration.

双核心六边形架构 (DCHA) Layer 2 应用门面层进程内直调槽位。
分层约定（数字越小越基础，Layer 0 = 地基）：Layer 4 产品消费层 → Layer 3 适配器层 → Layer 2 应用门面层（本槽位）→ Layer 1 领域核心层

Design doc: KnowledgePort -> AgentD(RAG) -> ResponsePort deterministic composition.

Layer 2 iron rules:
  - Zero dynamic planning logic
  - Zero direct access to domain Entity/Service
  - Only orchestrate stable + dynamic core via EngineOrchestrator (Facade Port)
"""

from __future__ import annotations

from typing import Any

from agentportcore.engine.application.engine_orchestrator import (
    EngineOrchestrator,
    RunRequest,
    RunResponse,
)


class ProductBFacade:
    """ProductB knowledge QA product - statically orchestrate EngineOrchestrator.

    Responsibility: Map "knowledge QA" product scenario deterministically
    to EngineOrchestrator pipeline. Contains NO dynamic planning logic
    (dynamic planning handled by Layer 1 dynamic core domain).
    """

    PRODUCT_SLUG = "product_b"

    def __init__(
        self,
        orchestrator: EngineOrchestrator | None = None,
        subject: str = "product_b_user",
    ) -> None:
        self._orchestrator = orchestrator or EngineOrchestrator()
        self._subject = subject

    async def answer_from_knowledge_base(
        self,
        question: str,
        knowledge_agents: list[dict[str, Any]] | None = None,
    ) -> RunResponse:
        """Knowledge QA - deterministic pipeline: KnowledgePort -> RAG Agent -> Response."""
        agents = knowledge_agents or [
            {
                "slug": "knowledge_retriever",
                "name": "KnowledgeRetrieverAgent",
                "capabilities": ["vector_search", "rerank"],
            },
            {"slug": "rag_responder", "name": "RAGResponderAgent", "capabilities": ["synthesize", "citation"]},
        ]
        req = RunRequest(
            subject=self._subject,
            user_input=question,
            available_agents=agents,
            eval_level="L1",
            enable_human_review=False,
        )
        return await self._orchestrator.run(req)

    async def multi_source_qa(
        self,
        question: str,
        source_config: dict[str, Any] | None = None,
    ) -> RunResponse:
        """Multi-source QA - orchestrate vector store + keyword search + knowledge graph fusion."""
        agents = [
            {"slug": "vector_search", "name": "VectorSearchAgent", "sources": ["vector_store"]},
            {"slug": "keyword_search", "name": "KeywordSearchAgent", "sources": ["keyword"]},
            {"slug": "graph_query", "name": "GraphQueryAgent", "sources": ["graph"]},
            {"slug": "answer_synthesizer", "name": "AnswerSynthesizerAgent", "role": "aggregator"},
        ]
        req = RunRequest(
            subject=self._subject,
            user_input=f"Multi-source QA: {question}",
            available_agents=agents,
            eval_level="L2",
        )
        return await self._orchestrator.run(req)