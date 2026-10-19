from __future__ import annotations

from typing import TYPE_CHECKING

from agentmesh.engines.langgraph_pg.config.settings import get_engine_settings
from agentmesh.shared.config.settings import get_settings
from loguru import logger

if TYPE_CHECKING:
    from agentmesh.engines.langgraph_pg.application.use_cases.run_executor import RunExecutor
    from agentmesh.engines.langgraph_pg.domain.ports.agent_registry import AgentRegistryPort
    from agentmesh.engines.langgraph_pg.domain.ports.checkpoint_store import CheckpointStorePort
    from agentmesh.engines.langgraph_pg.domain.ports.event_bus import EventBusPort
    from agentmesh.engines.langgraph_pg.domain.ports.execution_runtime import ExecutionRuntimePort
    from agentmesh.engines.langgraph_pg.domain.ports.lease_manager import LeaseManagerPort
    from agentmesh.engines.langgraph_pg.domain.ports.llm_gateway import LLMGatewayPort
    from agentmesh.engines.langgraph_pg.domain.ports.observability import ObservabilityPort
    from agentmesh.engines.langgraph_pg.domain.ports.run_repository import RunRepositoryPort
    from agentmesh.engines.langgraph_pg.domain.ports.sandbox import SandboxPort
    from agentmesh.engines.langgraph_pg.domain.ports.scheduler import SchedulerPort
    from agentmesh.engines.langgraph_pg.domain.ports.security_gateway import SecurityGatewayPort

_scheduler: SchedulerPort | None = None
_lease_manager: LeaseManagerPort | None = None
_run_repository: RunRepositoryPort | None = None
_event_bus: EventBusPort | None = None
_checkpoint_store: CheckpointStorePort | None = None
_execution_runtime: ExecutionRuntimePort | None = None
_security_gateway: SecurityGatewayPort | None = None
_llm_gateway: LLMGatewayPort | None = None
_sandbox: SandboxPort | None = None
_agent_registry: AgentRegistryPort | None = None
_observability: ObservabilityPort | None = None
_executor: RunExecutor | None = None


async def init_deps() -> None:
    global _scheduler, _lease_manager, _run_repository, _event_bus
    global _checkpoint_store, _execution_runtime, _security_gateway
    global _llm_gateway, _sandbox, _agent_registry, _observability, _executor

    from agentmesh.engines.langgraph_pg.application.use_cases.run_executor import RunExecutor
    from agentmesh.engines.langgraph_pg.infrastructure.asyncio_scheduler.scheduler import AsyncioTaskScheduler
    from agentmesh.engines.langgraph_pg.infrastructure.event_bus.pg_persistent import PgPersistentEventBus
    from agentmesh.engines.langgraph_pg.infrastructure.execution.graph_builder import ManifestGraphBuilder
    from agentmesh.engines.langgraph_pg.infrastructure.execution.langgraph_runtime import LangGraphExecutionRuntime
    from agentmesh.engines.langgraph_pg.infrastructure.llm.gateway import DefaultLLMGateway
    from agentmesh.engines.langgraph_pg.infrastructure.observability.otel_tracer import DefaultObservability
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.agent_registry import PostgresAgentRegistry
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.checkpoint_store import AsyncPostgresCheckpointStore
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.lease_manager_adapter import PostgresLeaseManager
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.run_repository import PostgresRunRepository
    from agentmesh.engines.langgraph_pg.infrastructure.postgres.security_gateway import PostgresSecurityGateway
    from agentmesh.engines.langgraph_pg.infrastructure.sandbox.adapter import DefaultSandbox

    es = get_engine_settings()

    _run_repository = PostgresRunRepository()
    _lease_manager = PostgresLeaseManager()
    _security_gateway = PostgresSecurityGateway()
    _agent_registry = PostgresAgentRegistry()

    if get_settings().EVENT_BUS_BACKEND == "pg_persist":
        _event_bus = PgPersistentEventBus()
    else:
        from agentmesh.engines.langgraph_pg.infrastructure.event_bus.memory import MemoryEventBus

        _event_bus = MemoryEventBus()

    _scheduler = AsyncioTaskScheduler(pg_notify_channel=es.PG_NOTIFY_NEW_RUN_CHANNEL)
    _checkpoint_store = AsyncPostgresCheckpointStore()
    _execution_runtime = LangGraphExecutionRuntime()
    _llm_gateway = DefaultLLMGateway()
    _sandbox = DefaultSandbox()
    _observability = DefaultObservability()

    await _scheduler.start()

    if _checkpoint_store is not None:
        try:
            await _checkpoint_store.setup()
            saver = _checkpoint_store.get_langgraph_saver()
            if saver is not None and hasattr(_execution_runtime, "set_checkpointer"):
                _execution_runtime.set_checkpointer(saver)
                logger.info("[deps] Injected LangGraph AsyncPostgresSaver into execution runtime")
        except Exception as e:
            logger.warning(f"Checkpoint store setup failed: {e}")

# RunExecutor takes no args — pulls all deps from global singleton_getters
    _executor = RunExecutor()

    from agentmesh.engines.langgraph_pg.agents.chatbot.manifest import BUILTIN_AGENTS

    for slug, manifest in BUILTIN_AGENTS.items():
        try:
            await _agent_registry.upsert(manifest)
            logger.info(f"Auto-registered built-in agent: {slug}")
        except Exception as e:
            logger.warning(f"Failed to auto-register agent {slug}: {e}")


async def reset_deps() -> None:
    global _scheduler, _lease_manager, _run_repository, _event_bus
    global _checkpoint_store, _execution_runtime, _security_gateway
    global _llm_gateway, _sandbox, _agent_registry, _observability, _executor

    if _scheduler is not None:
        await _scheduler.stop()

    from agentmesh.shared.database import dispose_engine

    await dispose_engine()

    _scheduler = None
    _lease_manager = None
    _run_repository = None
    _event_bus = None
    _checkpoint_store = None
    _execution_runtime = None
    _security_gateway = None
    _llm_gateway = None
    _sandbox = None
    _agent_registry = None
    _observability = None
    _executor = None


def get_scheduler() -> SchedulerPort:
    assert _scheduler is not None, "deps not initialized."  # noqa: S101
    return _scheduler


def get_lease_manager() -> LeaseManagerPort:
    assert _lease_manager is not None, "deps not initialized."  # noqa: S101
    return _lease_manager


def get_run_repository() -> RunRepositoryPort:
    assert _run_repository is not None, "deps not initialized."  # noqa: S101
    return _run_repository


def get_event_bus() -> EventBusPort:
    assert _event_bus is not None, "deps not initialized."  # noqa: S101
    return _event_bus


def get_checkpoint_store() -> CheckpointStorePort | None:
    return _checkpoint_store


def get_execution_runtime() -> ExecutionRuntimePort:
    assert _execution_runtime is not None, "deps not initialized."  # noqa: S101
    return _execution_runtime


def get_security_gateway() -> SecurityGatewayPort:
    assert _security_gateway is not None, "deps not initialized."  # noqa: S101
    return _security_gateway


def get_llm_gateway() -> LLMGatewayPort:
    assert _llm_gateway is not None, "deps not initialized."  # noqa: S101
    return _llm_gateway


def get_sandbox() -> SandboxPort:
    assert _sandbox is not None, "deps not initialized."  # noqa: S101
    return _sandbox


def get_agent_registry() -> AgentRegistryPort:
    assert _agent_registry is not None, "deps not initialized."  # noqa: S101
    return _agent_registry


def get_observability() -> ObservabilityPort:
    assert _observability is not None, "deps not initialized."  # noqa: S101
    return _observability


def get_executor() -> RunExecutor:
    assert _executor is not None, "deps not initialized."  # noqa: S101
    return _executor