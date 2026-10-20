from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agenthexcore.engine.domain.ports import (
        A2ATaskRepositoryPort,
        AgentManifestRepositoryPort,
        AgentRegistryPort,
        DAGStateRepositoryPort,
        EmbeddingsPort,
        EventBusPort,
        KnowledgeBasePort,
        LeaseManagerPort,
        LLMFactoryPort,
        LLMGatewayPort,
        LoggerPort,
        MetricsPort,
        RunRepositoryPort,
        SandboxPort,
        SchedulerPort,
        SecurityGatewayPort,
        SkillRepositoryPort,
        StepTracerPort,
    )
    from agenthexcore.engine.domain.ports.message_repository import (
        ConversationRepositoryPort,
        MessageRepositoryPort,
    )


warnings.warn(
    "RunApplicationService is deprecated — use EngineOrchestrator instead. "
    "See engine.application.engine_orchestrator.EngineOrchestrator",
    DeprecationWarning,
    stacklevel=2,
)

@dataclass
class RunApplicationService:
    run_repository: RunRepositoryPort | None = None
    agent_registry: AgentRegistryPort | None = None
    llm_gateway: LLMGatewayPort | None = None
    llm_factory: LLMFactoryPort | None = None
    sandbox: SandboxPort | None = None
    knowledge_base: KnowledgeBasePort | None = None
    message_repository: MessageRepositoryPort | None = None
    conversation_repository: ConversationRepositoryPort | None = None
    a2a_task_repository: A2ATaskRepositoryPort | None = None
    dag_state_repository: DAGStateRepositoryPort | None = None
    lease_manager: LeaseManagerPort | None = None
    security_gateway: SecurityGatewayPort | None = None
    metrics: MetricsPort | None = None
    step_tracer: StepTracerPort | None = None
    step_span_bridge: Any = None
    manifest_repository: AgentManifestRepositoryPort | None = None
    skill_repository: SkillRepositoryPort | None = None
    logger: LoggerPort | None = None
    scheduler: SchedulerPort | None = None
    event_bus: EventBusPort | None = None
    embeddings: EmbeddingsPort | None = None
    db_manager: Any = None

    def ensure(self) -> "RunApplicationService":
        from agenthexcore.engine.application import deps as _deps

        if self.run_repository is None:
            self.run_repository = _deps.run_repository
        if self.agent_registry is None:
            self.agent_registry = _deps.agent_registry
        if self.llm_gateway is None:
            self.llm_gateway = _deps.llm_gateway
        if self.llm_factory is None:
            self.llm_factory = _deps.llm_factory
        if self.sandbox is None:
            self.sandbox = _deps.sandbox
        if self.knowledge_base is None:
            self.knowledge_base = _deps.knowledge_base
        if self.message_repository is None:
            self.message_repository = _deps.message_repository
        if self.conversation_repository is None:
            self.conversation_repository = _deps.conversation_repository
        if self.a2a_task_repository is None:
            self.a2a_task_repository = _deps.a2a_task_repository
        if self.dag_state_repository is None:
            self.dag_state_repository = _deps.dag_state_repository
        if self.lease_manager is None:
            self.lease_manager = _deps.lease_manager
        if self.security_gateway is None:
            self.security_gateway = _deps.security_gateway
        if self.metrics is None:
            self.metrics = _deps.metrics
        if self.step_tracer is None:
            self.step_tracer = _deps.step_tracer
        if self.step_span_bridge is None:
            self.step_span_bridge = _deps.step_span_bridge
        if self.manifest_repository is None:
            self.manifest_repository = _deps.manifest_repository
        if self.skill_repository is None:
            self.skill_repository = _deps.skill_repository
        if self.logger is None:
            self.logger = _deps.logger
        if self.scheduler is None:
            self.scheduler = _deps.scheduler
        if self.event_bus is None:
            self.event_bus = _deps.event_bus
        if self.embeddings is None:
            self.embeddings = _deps.embeddings
        if self.db_manager is None:
            self.db_manager = _deps.db_manager
        return self