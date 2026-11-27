from __future__ import annotations

"""Application 层依赖注入中心 — 承载两类职责。

职责 A (基础设施 DI 单例):
  通过 init_deps() 注入 Postgres/EventBus/LLM Gateway/Sandbox 等基础设施 Port 实现。
  这些是 Infrastructure 层实现，延迟 import 避免循环依赖。

职责 B (Domain Service 工厂):
  统一管理 Application 层对 domain.dynamic.services / domain.stable.services 的访问。
  Application 层 adapter/use_cases 禁止直接 import domain.services.*，必须通过本文件工厂函数。
  这是架构边界检查器唯一豁免的 domain.service 访问路径。
"""

import threading
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.ports.event_bus import StreamEvent

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports import (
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
        MemoryOrchestrationPort,
        MetricsPort,
        RunRepositoryPort,
        SandboxPort,
        SchedulerPort,
        SecurityGatewayPort,
        SkillRepositoryPort,
        StepTracerPort,
    )
    from agentportcore.engine.domain.ports.message_repository import ConversationRepositoryPort, MessageRepositoryPort

__all__ = [
    "StreamEvent",
    "init_deps",
    "reset_deps",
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
_checkpoint_store: Any = None

_config_loader: Any = None
_plan_learning: Any = None
_agent_factory: Any = None
_fed_router: Any = None
_time_travel: Any = None
_plan_memory_retriever: Any = None
_memory_orchestration: MemoryOrchestrationPort | None = None


def init_deps() -> None:
    global _initialized
    global _run_repository, _agent_registry, _llm_gateway
    global _message_repository, _conversation_repository, _a2a_task_repository
    global _dag_state_repository, _lease_manager, _security_gateway
    global _metrics, _step_tracer, _step_span_bridge
    global _manifest_repository, _skill_repository, _logger, _scheduler, _event_bus
    global _embeddings, _llm_factory, _sandbox, _knowledge_base, _knowledge_acl, _knowledge_cache, _db_manager
    global _checkpoint_store
    global _config_loader, _plan_learning, _agent_factory, _fed_router, _time_travel, _plan_memory_retriever
    global _memory_orchestration

    if _initialized:
        return

    with _init_lock:
        if _initialized:
            return

        from agentportcore.engine.agents.registry import agent_registry as _unified_agent_registry
        from agentportcore.engine.application.runtime_config import set_runtime_config as _set_runtime_config
        from agentportcore.engine.config.settings import get_settings as _get_settings
        from agentportcore.engine.infrastructure import PostgresRunRepository, get_llm_gateway
        from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler as _inf_scheduler
        from agentportcore.engine.infrastructure.embeddings.adapter import get_embeddings_adapter
        from agentportcore.engine.infrastructure.event_bus import event_bus as _inf_event_bus
        from agentportcore.engine.infrastructure.knowledge.adapter import get_knowledge_base_adapter
        from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
        from agentportcore.engine.infrastructure.observability import metrics as _metrics_collector
        from agentportcore.engine.infrastructure.observability.logger_adapter import LoguruLogger
        from agentportcore.engine.infrastructure.observability.step_span_bridge import (
            step_span_bridge as _inf_step_span,
        )
        from agentportcore.engine.infrastructure.observability.step_tracer import step_tracer as _step_tracer_impl
        from agentportcore.engine.infrastructure.postgres.a2a_task_repository import PostgresA2ATaskRepository
        from agentportcore.engine.infrastructure.postgres.dag_state_repository import PostgresDAGStateRepository
        from agentportcore.engine.infrastructure.postgres.database import db_manager as _inf_db_manager
        from agentportcore.engine.infrastructure.postgres.lease_manager import WORKER_ID
        from agentportcore.engine.infrastructure.postgres.lease_manager_adapter import PostgresLeaseManager
        from agentportcore.engine.infrastructure.postgres.manifest_repository_adapter import (
            PostgresAgentManifestRepository,
        )
        from agentportcore.engine.infrastructure.postgres.message_repository import (
            PostgresConversationRepository,
            PostgresMessageRepository,
        )
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import PostgresSecurityGateway
        from agentportcore.engine.infrastructure.postgres.skill_repository_adapter import PostgresSkillRepository
        from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter
        from loguru import logger

        from agentportcore.engine.config_loader.loader import ConfigDomainLoaderV5, LoaderConfig
        from agentportcore.engine.config_loader.agent_factory import AgentFactory
        from agentportcore.engine.config_loader.plan_memory import PlanMemoryRetriever
        from agentportcore.engine.config_loader.plan_learning import PlanLearningMiddleware
        from agentportcore.engine.federation.remote import FederationRouter
        from agentportcore.engine.orchestrator.time_travel import TimeTravelService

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
            from agentportcore.engine.infrastructure.sandbox.manager import sandbox_manager as _sm

            _sm._event_bus = _event_bus

            async def _sandbox_persist(action: str, session_id: str, payload: dict) -> None:
                try:
                    from agentportcore.engine.infrastructure.postgres.sandbox_repository import (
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

        try:
            from agentportcore.engine.infrastructure.checkpoint.pg_backend import pg_checkpoint_backend

            _checkpoint_store = pg_checkpoint_backend
        except Exception:
            from agentportcore.engine.domain.ports.checkpoint_store import NullCheckpointStore

            _checkpoint_store = NullCheckpointStore()

        try:
            _loader_cfg = LoaderConfig()
            _config_loader = ConfigDomainLoaderV5(cfg=_loader_cfg)
            logger.info("[实施方案5.1] ConfigDomainLoaderV5 instantiated (pg_pool延迟)")
        except Exception as exc:
            logger.debug(f"[实施方案5.1] ConfigDomainLoaderV5 init skipped: {exc}")
            _config_loader = None

        try:
            _plan_learning = PlanLearningMiddleware(pg_pool=None)
            logger.info("[实施方案5.4] PlanLearningMiddleware instantiated")
        except Exception as exc:
            logger.debug(f"[实施方案5.4] PlanLearningMiddleware init skipped: {exc}")
            _plan_learning = None

        try:
            _plan_memory_retriever = PlanMemoryRetriever(
                pg_pool=None, config_loader=_config_loader,
            )
            logger.info("[实施方案5.2] PlanMemoryRetriever instantiated")
        except Exception as exc:
            logger.debug(f"[实施方案5.2] PlanMemoryRetriever init skipped: {exc}")
            _plan_memory_retriever = None

        try:
            _fed_router = FederationRouter()
            logger.info("[实施方案5.8] FederationRouter instantiated")
        except Exception as exc:
            logger.debug(f"[实施方案5.8] FederationRouter init skipped: {exc}")
            _fed_router = None

        try:
            _time_travel = TimeTravelService()
            logger.info("[实施方案5.5] TimeTravelService instantiated")
        except Exception as exc:
            logger.debug(f"[实施方案5.5] TimeTravelService init skipped: {exc}")
            _time_travel = None

        try:
            _agent_factory = AgentFactory(
                config_loader=_config_loader,
                plan_learning=_plan_learning,
                llm_factory=_llm_factory,
                pg_pool=None,
                checkpointer=getattr(_checkpoint_store, "saver", None),
                federation_router=_fed_router,
            )
            logger.info("[实施方案5.3] AgentFactory instantiated ✅")
        except Exception as exc:
            logger.debug(f"[实施方案5.3] AgentFactory init skipped: {exc}")
            _agent_factory = None

        try:
            from agentportcore.engine.agents.memory.port_adapter import get_memory_orchestration_adapter

            _memory_orchestration = get_memory_orchestration_adapter()
            logger.info("[记忆解耦] MemoryOrchestrationAdapter wired via MemoryOrchestrationPort")
        except Exception as exc:
            logger.debug(f"[记忆解耦] MemoryOrchestrationAdapter init skipped: {exc}")
            _memory_orchestration = None

        _initialized = True
        logger.info(
            "Application deps initialized: 23 ports wired + 6 实施方案模块 "
            "(ConfigDomainLoaderV5, PlanMemoryRetriever, PlanLearningMiddleware, "
            "AgentFactory, FederationRouter, TimeTravelService)"
        )


def reset_deps() -> None:
    global _initialized
    global _run_repository, _agent_registry, _llm_gateway
    global _message_repository, _conversation_repository, _a2a_task_repository
    global _dag_state_repository, _lease_manager, _security_gateway
    global _metrics, _step_tracer, _step_span_bridge
    global _manifest_repository, _skill_repository, _logger, _scheduler, _event_bus
    global _embeddings, _llm_factory, _sandbox, _knowledge_base, _knowledge_acl, _knowledge_cache, _db_manager
    global _checkpoint_store
    global _config_loader, _plan_learning, _agent_factory, _fed_router, _time_travel, _plan_memory_retriever
    global _memory_orchestration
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
    _checkpoint_store = None
    _config_loader = None
    _agent_factory = None
    _time_travel = None
    _plan_memory_retriever = None
    _memory_orchestration = None

    _plan_learning_ref = _plan_learning
    _fed_router_ref = _fed_router
    _plan_learning = None
    _fed_router = None

    import asyncio
    try:
        if _plan_learning_ref is not None:
            asyncio.get_event_loop().create_task(_plan_learning_ref.stop())
    except Exception:
        pass
    try:
        if _fed_router_ref is not None:
            asyncio.get_event_loop().create_task(_fed_router_ref.close_all())
    except Exception:
        pass

    _initialized = False


# ──────────────────────────────────────────────────────────────────
# Domain Service Factory — 集中管理对 domain.dynamic.services 的延迟 import。
# Application 层的 adapter / use_cases 禁止直接 import domain.dynamic.services.*，
# 必须通过本文件的工厂函数间接获取。
# ──────────────────────────────────────────────────────────────────

def get_dag_plan_builder():
    """[DEPRECATED 2026-11-05] Phase 6 DagPlanBuilder 已删除, 返回 None.
    新架构使用 build_plan_tiered / build_plan_from_query (dag_plan.py)."""
    return None


def make_build_plan_input(
    query: str,
    primary_agent: str,
    plan_type: str,
    complexity_level,
    sub_agents: list[str] | None = None,
    need_verify: bool = False,
):
    from agentportcore.engine.domain.value_objects.planner import BuildPlanInput

    return BuildPlanInput(
        query=query,
        primary_agent=primary_agent,
        plan_type=plan_type,
        complexity_level=complexity_level,
        sub_agents=sub_agents or [],
        need_verify=need_verify,
    )


def get_collab_config():
    from agentportcore.engine.domain.dynamic.services.bounded_collaboration import BoundedCollaborationConfig

    return BoundedCollaborationConfig()


def get_collab_orchestrator(config=None):
    from agentportcore.engine.domain.dynamic.services.bounded_collaboration import BoundedCollaborationOrchestrator

    return BoundedCollaborationOrchestrator(config=config)


def get_collaboration_state_enum():
    from agentportcore.engine.domain.dynamic.services.bounded_collaboration import CollaborationState

    return CollaborationState


def get_complexity_estimator():
    from agentportcore.engine.domain.dynamic.services.complexity_estimator import ComplexityEstimator

    return ComplexityEstimator()


def get_main_workflow():
    """获取主 Workflow 固定骨架（内置确定性外壳）。

    主运行路径必须使用固定骨架：MainSkeletonRunner 的 handler 绑定到固定
    node_id (security_gate/approval/execute/closure)，PG 热更新版可能改写 node_id
    导致派发失配，故这里固定取内置骨架。
    """
    from agentportcore.engine.domain.dynamic.services.main_workflow import get_default_main_workflow

    return get_default_main_workflow()


def get_subagent_executor(run_repo=None):
    from agentportcore.engine.domain.dynamic.services.subagent_executor import SubagentExecutor

    return SubagentExecutor(run_repo=run_repo)


def get_context_registry():
    from agentportcore.engine.domain.entities.context import BaseContext

    class _InMemoryContextRegistry:
        def __init__(self) -> None:
            self._registry: dict[str, type[BaseContext]] = {}
            self._registry["base"] = BaseContext

        def register(self, slug: str, context_cls: type[BaseContext]) -> None:
            self._registry[slug] = context_cls

        def get(self, slug: str):
            return self._registry.get(slug)

        def list_all(self) -> dict[str, type[BaseContext]]:
            return dict(self._registry)

    if not hasattr(get_context_registry, "_instance"):
        object.__setattr__(get_context_registry, "_instance", _InMemoryContextRegistry())
    return getattr(get_context_registry, "_instance")


def get_agent_config_instance_repo():
    from agentportcore.engine.infrastructure.postgres.agent_config_instance_repository import (
        PostgresAgentConfigInstanceRepo,
    )

    if not hasattr(get_agent_config_instance_repo, "_instance"):
        object.__setattr__(get_agent_config_instance_repo, "_instance", PostgresAgentConfigInstanceRepo())
    return getattr(get_agent_config_instance_repo, "_instance")


def get_agent_config_service():
    from agentportcore.engine.application.use_cases.agent_config_service import AgentConfigService

    return AgentConfigService(
        instance_port=get_agent_config_instance_repo(),
        context_registry=get_context_registry(),
    )


_DEPS_EXPORT_MAP: dict[str, str] = {
    "run_repository": "_run_repository",
    "agent_registry": "_agent_registry",
    "llm_gateway": "_llm_gateway",
    "message_repository": "_message_repository",
    "conversation_repository": "_conversation_repository",
    "a2a_task_repository": "_a2a_task_repository",
    "dag_state_repository": "_dag_state_repository",
    "lease_manager": "_lease_manager",
    "security_gateway": "_security_gateway",
    "metrics": "_metrics",
    "step_tracer": "_step_tracer",
    "step_span_bridge": "_step_span_bridge",
    "manifest_repository": "_manifest_repository",
    "skill_repository": "_skill_repository",
    "logger": "_logger",
    "scheduler": "_scheduler",
    "event_bus": "_event_bus",
    "embeddings": "_embeddings",
    "llm_factory": "_llm_factory",
    "sandbox": "_sandbox",
    "knowledge_base": "_knowledge_base",
    "knowledge_acl": "_knowledge_acl",
    "knowledge_cache": "_knowledge_cache",
    "db_manager": "_db_manager",
    "checkpoint_store": "_checkpoint_store",
    "config_loader": "_config_loader",
    "agent_factory": "_agent_factory",
    "plan_memory_retriever": "_plan_memory_retriever",
    "plan_learning": "_plan_learning",
    "fed_router": "_fed_router",
    "time_travel": "_time_travel",
    "memory_orchestration": "_memory_orchestration",
}


def __getattr__(name: str) -> Any:
    if name in _DEPS_EXPORT_MAP:
        if not globals().get("_initialized"):
            init_deps()
        val = globals()[_DEPS_EXPORT_MAP[name]]
        if val is None:
            raise RuntimeError(
                f"deps.{name!r} not initialized — call init_deps() first"
            )
        return val
    raise AttributeError(f"module 'deps' has no attribute {name!r}")