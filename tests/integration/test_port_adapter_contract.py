"""Port-Adapter 合约验证测试

端口-适配器架构的核心保障：
- 每个 infrastructure Adapter 必须完整实现对应的 domain Port Protocol
- Protocol 的 isinstance() 运行时检查 + 方法签名完整性检查
- 任何 Adapter 缺少 Port 方法会在此处失败，而非生产运行时才暴露

这是 integration/ 分层的第一层：Port ↔ Adapter 合约
"""

from __future__ import annotations

import inspect

import pytest
from agentportcore.engine.domain import ports

ADAPTER_PORT_MAP: list[tuple[type, type]] = []


def _register(cls: type, port: type) -> None:
    ADAPTER_PORT_MAP.append((cls, port))


def _collect() -> None:
    from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import AsyncioTaskScheduler
    from agentportcore.engine.infrastructure.embeddings.adapter import OpenAIEmbeddingsAdapter
    from agentportcore.engine.infrastructure.knowledge.adapter import PostgresKnowledgeBaseAdapter
    from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import LangChainLLMFactory
    from agentportcore.engine.infrastructure.llm_gateway.provider_gateway import LLMProviderGateway
    from agentportcore.engine.infrastructure.observability.logger_adapter import LoguruLogger
    from agentportcore.engine.infrastructure.observability.metrics import MetricsCollector as MetricsAdapter
    from agentportcore.engine.infrastructure.observability.step_tracer import StepTracer as StepTracerAdapter
    from agentportcore.engine.infrastructure.postgres.lease_manager_adapter import PostgresLeaseManager
    from agentportcore.engine.infrastructure.postgres.run_repository import PostgresRunRepository
    from agentportcore.engine.infrastructure.sandbox.adapter import SandboxAdapter

    _register(SandboxAdapter, ports.SandboxPort)
    _register(PostgresKnowledgeBaseAdapter, ports.KnowledgeBasePort)
    _register(OpenAIEmbeddingsAdapter, ports.EmbeddingsPort)
    _register(PostgresLeaseManager, ports.LeaseManagerPort)
    _register(PostgresRunRepository, ports.RunRepositoryPort)
    _register(LLMProviderGateway, ports.LLMGatewayPort)
    _register(LangChainLLMFactory, ports.LLMFactoryPort)
    _register(LoguruLogger, ports.LoggerPort)
    _register(AsyncioTaskScheduler, ports.SchedulerPort)
    _register(MetricsAdapter, ports.MetricsPort)
    _register(StepTracerAdapter, ports.StepTracerPort)


_collect()


@pytest.mark.parametrize(
    "adapter_cls,port_cls",
    ADAPTER_PORT_MAP,
    ids=[f"{a.__name__}<:{p.__name__}" for a, p in ADAPTER_PORT_MAP],
)
def test_adapter_conforms_to_port_protocol(adapter_cls: type, port_cls: type) -> None:
    assert isinstance(adapter_cls, port_cls), f"{adapter_cls.__name__} 未通过 {port_cls.__name__} Protocol 运行时检查"


@pytest.mark.parametrize(
    "adapter_cls,port_cls",
    ADAPTER_PORT_MAP,
    ids=[f"{a.__name__}<:{p.__name__}" for a, p in ADAPTER_PORT_MAP],
)
def test_adapter_has_all_port_methods(adapter_cls: type, port_cls: type) -> None:
    port_public = {m for m in dir(port_cls) if not m.startswith("_")}
    adapter_public = {m for m in dir(adapter_cls) if not m.startswith("_")}
    missing = port_public - adapter_public
    assert not missing, f"{adapter_cls.__name__} 缺少 Port 方法: {missing}"


@pytest.mark.parametrize(
    "adapter_cls,port_cls",
    ADAPTER_PORT_MAP,
    ids=[f"{a.__name__}<:{p.__name__}" for a, p in ADAPTER_PORT_MAP],
)
def test_adapter_method_signatures_compatible(adapter_cls: type, port_cls: type) -> None:
    port_methods = {
        name: inspect.signature(m)
        for name, m in inspect.getmembers(port_cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    adapter_methods = {
        name: inspect.signature(m)
        for name, m in inspect.getmembers(adapter_cls, predicate=inspect.isfunction)
        if not name.startswith("_")
    }

    for name, port_sig in port_methods.items():
        if name not in adapter_methods:
            continue
        adapter_sig = adapter_methods[name]
        port_params = [p for p in port_sig.parameters if p != "self"]
        adapter_params = [p for p in adapter_sig.parameters if p != "self"]
        assert port_params == adapter_params, (
            f"{adapter_cls.__name__}.{name} 参数不匹配 Port: port={port_params} adapter={adapter_params}"
        )
