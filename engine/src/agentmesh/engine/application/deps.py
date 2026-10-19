from __future__ import annotations

import threading
from typing import Any

from agentmesh.engine.domain.ports import (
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
from agentmesh.engine.domain.ports.event_bus import StreamEvent
from agentmesh.engine.domain.ports.message_repository import ConversationRepositoryPort, MessageRepositoryPort

__all__ = [
    "StreamEvent",
    "a2a_task_repository",
    "agent_registry",
    "conversation_repository",
    "dag_state_repository",
    "db_manager",
    "embeddings",
    "event_bus",
    "init_deps",
    "knowledge_base",
    "lease_manager",
    "llm_factory",
    "llm_gateway",
    "logger",
    "manifest_repository",
    "message_repository",
    "metrics",
    "reset_deps",
    "run_repository",
    "sandbox",
    "scheduler",
    "security_gateway",
    "skill_repository",
    "step_span_bridge",
    "step_tracer",
]

_initialized = False
_init_lock = threading.Lock()

_run_repository: RunRepositoryPort | None = None
_agent_registry: AgentRegistryPort | None = None
_llm_gateway: LLMGatewayPort | None = None
_message_repository: MessageRepositoryPort | None = None
_conversation_repository: ConversationRepositoryPort | None = None
_a2a_task_repository: A2ATaskRepositoryPort | None = None
_dag_state_repository: DAGStateRepositoryPort | None = None
_lease_manager: LeaseManagerPort | None = None
_security_gateway: SecurityGatewayPort | None = None
_metrics: MetricsPort | None = None
_step_tracer: StepTracerPort | None = None
_step_span_bridge: Any = None
_manifest_repository: AgentManifestRepositoryPort | None = None
_skill_repository: SkillRepositoryPort | None = None
_logger: LoggerPort | None = None
_scheduler: SchedulerPort | None = None
_event_bus: EventBusPort | None = None
_embeddings: EmbeddingsPort | None = None
_llm_factory: LLMFactoryPort | None = None
_sandbox: SandboxPort | None = None
_knowledge_base: KnowledgeBasePort | None = None
_knowledge_acl: Any = None
_knowledge_cache: Any = None
_db_manager: Any = None


def init_deps() -> None:
    global _initialized
    global _run_repository, _agent_registry, _llm_gateway
    global _message_repository, _conversation_repository, _a2a_task_repository
    global _dag_state_repository, _lease_manager, _security_gateway
    global _metrics, _step_tracer, _step_span_bridge
    global _manifest_repository, _skill_repository, _logger, _scheduler, _event_bus
    global _embeddings, _llm_factory, _sandbox, _knowledge_base, _knowledge_acl, _knowledge_cache, _db_manager

    if _initialized:
        return

    with _init_lock:
        if _initialized:
            return

        from agentmesh.engine.agents.registry import agent_registry as _unified_agent_registry
        from agentmesh.engine.config.settings import get_settings as _get_settings
        from agentmesh.engine.domain.ports.runtime_config import set_runtime_config as _set_runtime_config
        from agentmesh.engine.infrastructure import PostgresRunRepository, get_llm_gateway
        from agentmesh.engine.infrastructure.asyncio_scheduler.scheduler import scheduler as _inf_scheduler
        from agentmesh.engine.infrastructure.embeddings.adapter import get_embeddings_adapter
        from agentmesh.engine.infrastructure.event_bus import event_bus as _inf_event_bus
        from agentmesh.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
        from agentmesh.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
        from agentmesh.engine.infrastructure.observability import metrics as _metrics_collector
        from agentmesh.engine.infrastructure.observability.logger_adapter import LoguruLogger
        from agentmesh.engine.infrastructure.observability.step_span_bridge import step_span_bridge as _inf_step_span
        from agentmesh.engine.infrastructure.observability.step_tracer import step_tracer as _step_tracer_impl
        from agentmesh.engine.infrastructure.postgres.a2a_task_repository import PostgresA2ATaskRepository
        from agentmesh.engine.infrastructure.postgres.dag_state_repository import PostgresDAGStateRepository
        from agentmesh.engine.infrastructure.postgres.database import db_manager as _inf_db_manager
        from agentmesh.engine.infrastructure.postgres.lease_manager import WORKER_ID
        from agentmesh.engine.infrastructure.postgres.lease_manager_adapter import PostgresLeaseManager
        from agentmesh.engine.infrastructure.postgres.manifest_repository_adapter import PostgresAgentManifestRepository
        from agentmesh.engine.infrastructure.postgres.message_repository import (
            PostgresConversationRepository,
            PostgresMessageRepository,
        )
        from agentmesh.engine.infrastructure.postgres.security_gateway_adapter import PostgresSecurityGateway
        from agentmesh.engine.infrastructure.postgres.skill_repository_adapter import PostgresSkillRepository
        from agentmesh.engine.infrastructure.sandbox.adapter import get_sandbox_adapter
        from loguru import logger

        class _SettingsRuntimeConfigAdapter:
            def __init__(self) -> None:
                self._s = _get_settings()

            @property
            def verifier_enabled(self) -> bool:
                return self._s.verifier_enabled

            @property
            def verifier_mode(self) -> str:
                return self._s.verifier_mode

            @property
            def verifier_max_sandbox_timeout_seconds(self) -> int:
                return self._s.verifier_max_sandbox_timeout_seconds

            @property
            def collaboration_max_collaborators(self) -> int:
                return self._s.collaboration_max_collaborators

            @property
            def collaboration_max_debate_rounds(self) -> int:
                return self._s.collaboration_max_debate_rounds

            @property
            def collaboration_consensus_threshold(self) -> float:
                return self._s.collaboration_consensus_threshold

            @property
            def collaboration_min_for_consensus(self) -> int:
                return self._s.collaboration_min_for_consensus

            @property
            def eval_l1_enabled(self) -> bool:
                return self._s.eval_l1_enabled

            @property
            def eval_l2_enabled(self) -> bool:
                return self._s.eval_l2_enabled

            @property
            def eval_aggregate_weight_l1(self) -> float:
                return self._s.eval_aggregate_weight_l1

            @property
            def eval_aggregate_weight_l2(self) -> float:
                return self._s.eval_aggregate_weight_l2

            @property
            def eval_aggregate_weight_l3(self) -> float:
                return self._s.eval_aggregate_weight_l3

            @property
            def agent_market_enabled(self) -> bool:
                return self._s.agent_market_enabled

            @property
            def agent_market_flush_interval_seconds(self) -> int:
                return self._s.agent_market_flush_interval_seconds

        _set_runtime_config(_SettingsRuntimeConfigAdapter())

        _run_repository = PostgresRunRepository()
        _agent_registry = _unified_agent_registry
        _llm_gateway = get_llm_gateway()
        _llm_factory = get_llm_factory()
        _sandbox = get_sandbox_adapter()
        _knowledge_base = get_knowledge_base_adapter()
        _message_repository = PostgresMessageRepository()
        _conversation_repository = PostgresConversationRepository()
        _a2a_task_repository = PostgresA2ATaskRepository()
        _dag_state_repository = PostgresDAGStateRepository()
        _lease_manager = PostgresLeaseManager(WORKER_ID)
        _security_gateway = PostgresSecurityGateway()
        _metrics = _metrics_collector
        _step_tracer = _step_tracer_impl
        _step_span_bridge = _inf_step_span
        _manifest_repository = PostgresAgentManifestRepository()
        _skill_repository = PostgresSkillRepository()
        _logger = LoguruLogger()
        _scheduler = _inf_scheduler
        _event_bus = _inf_event_bus
        try:
            from agentmesh.engine.infrastructure.sandbox.manager import sandbox_manager as _sm

            _sm._event_bus = _event_bus

            async def _sandbox_persist(action: str, session_id: str, payload: dict) -> None:
                try:
                    from agentmesh.engine.infrastructure.postgres.sandbox_repository import (
                        PostgresSandboxSessionRepository,
                    )

                    repo = PostgresSandboxSessionRepository()
                    tenant_id = payload.get("tenant_id", "default")
                    if action == "create":
                        await repo.save_session(session_id, payload)
                    elif action == "destroy":
                        await repo.mark_destroyed(session_id, tenant_id)
                    elif action == "history":
                        await repo.add_history(session_id, tenant_id, payload)
                except Exception as exc:
                    logger.debug(f"sandbox persist skipped (pg unavailable?): {exc}")

            _sm._persist_callback = _sandbox_persist
        except Exception:
            pass
        _embeddings = get_embeddings_adapter()
        _db_manager = _inf_db_manager

        _initialized = True
        logger.info(
            "Application deps initialized: 21 ports wired (repositories, gateways, adapters, schedulers, event_bus)"
        )


def reset_deps() -> None:
    global _initialized
    global _run_repository, _agent_registry, _llm_gateway
    global _message_repository, _conversation_repository, _a2a_task_repository
    global _dag_state_repository, _lease_manager, _security_gateway
    global _metrics, _step_tracer, _step_span_bridge
    global _manifest_repository, _skill_repository, _logger, _scheduler, _event_bus
    global _embeddings, _llm_factory, _sandbox, _knowledge_base, _knowledge_acl, _knowledge_cache, _db_manager
    _run_repository = None
    _agent_registry = None
    _llm_gateway = None
    _llm_factory = None
    _sandbox = None
    _knowledge_base = None
    _knowledge_acl = None
    _knowledge_cache = None
    _message_repository = None
    _conversation_repository = None
    _a2a_task_repository = None
    _dag_state_repository = None
    _lease_manager = None
    _security_gateway = None
    _metrics = None
    _step_tracer = None
    _step_span_bridge = None
    _manifest_repository = None
    _skill_repository = None
    _logger = None
    _scheduler = None
    _event_bus = None
    _embeddings = None
    _db_manager = None
    _initialized = False


def __getattr__(name: str) -> Any:
    if not _initialized:
        init_deps()

    mapping = {
        "run_repository": _run_repository,
        "agent_registry": _agent_registry,
        "llm_gateway": _llm_gateway,
        "llm_factory": _llm_factory,
        "sandbox": _sandbox,
        "knowledge_base": _knowledge_base,
        "knowledge_acl": _knowledge_acl,
        "knowledge_cache": _knowledge_cache,
        "message_repository": _message_repository,
        "conversation_repository": _conversation_repository,
        "a2a_task_repository": _a2a_task_repository,
        "dag_state_repository": _dag_state_repository,
        "lease_manager": _lease_manager,
        "security_gateway": _security_gateway,
        "metrics": _metrics,
        "step_tracer": _step_tracer,
        "step_span_bridge": _step_span_bridge,
        "manifest_repository": _manifest_repository,
        "skill_repository": _skill_repository,
        "logger": _logger,
        "scheduler": _scheduler,
        "event_bus": _event_bus,
        "embeddings": _embeddings,
        "db_manager": _db_manager,
        "StreamEvent": StreamEvent,
    }
    if name in mapping and mapping[name] is not None:
        return mapping[name]
    raise AttributeError(f"module 'agentmesh.application.deps' has no attribute {name!r} — did you call init_deps()?")
