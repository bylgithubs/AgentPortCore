"""Core Port Protocol 双向契约验证测试 — 方案2三层六边形架构铁律③

验证 Core Domain（stable + dynamic）的所有 Port 默认实现
必须满足 Port Protocol 的方法签名、返回类型、运行时 isinstance 三重约束。

覆盖范围：
  Stable Domain CoreFacadePort 5 端口：
    PermissionPort | QuotaPort | ConsistencyPort | DataModelPort | EngineServicePort
  Dynamic Domain 4 组 Port：
    PlanningPort | CollaborationPort | SemanticPort | InterventionPort
"""

from __future__ import annotations

import inspect
from typing import Protocol, get_type_hints

import pytest
from agenthexcore.engine.domain.dynamic import (
    CollaborationPort,
    CollaborationPortImpl,
    DynamicPortBundle,
    InterventionPort,
    InterventionPortImpl,
    PlanningPort,
    PlanningPortImpl,
    SemanticPort,
    SemanticPortImpl,
    get_dynamic_bundle,
)
from agenthexcore.engine.domain.stable import (
    ConsistencyPort,
    CoreFacade,
    CoreFacadePort,
    DataModelPort,
    EngineServicePort,
    PermissionPort,
    QuotaPort,
    get_core_facade,
)

STABLE_PORT_IMPL_MAP: list[tuple[object, type[Protocol], str]] = [
    (get_core_facade().permission, PermissionPort, "CoreFacade.permission"),
    (get_core_facade().quota, QuotaPort, "CoreFacade.quota"),
    (get_core_facade().consistency, ConsistencyPort, "CoreFacade.consistency"),
    (get_core_facade().data_model, DataModelPort, "CoreFacade.data_model"),
    (get_core_facade().engine_service, EngineServicePort, "CoreFacade.engine_service"),
]

DYNAMIC_PORT_IMPL_MAP: list[tuple[object, type[Protocol], str]] = [
    (get_dynamic_bundle().planning, PlanningPort, "DynamicPortBundle.planning"),
    (get_dynamic_bundle().collaboration, CollaborationPort, "DynamicPortBundle.collaboration"),
    (get_dynamic_bundle().semantic, SemanticPort, "DynamicPortBundle.semantic"),
    (get_dynamic_bundle().intervention, InterventionPort, "DynamicPortBundle.intervention"),
]

ALL_PORTS = STABLE_PORT_IMPL_MAP + DYNAMIC_PORT_IMPL_MAP


@pytest.mark.parametrize(
    ("impl", "port_protocol", "label"),
    ALL_PORTS,
    ids=[label for _, _, label in ALL_PORTS],
)
def test_port_impl_isinstance_protocol(impl: object, port_protocol: type[Protocol], label: str) -> None:
    assert isinstance(impl, port_protocol), (
        f"{label} 的实现 {type(impl).__name__} 未通过 {port_protocol.__name__} Protocol isinstance 检查"
    )


@pytest.mark.parametrize(
    ("impl", "port_protocol", "label"),
    ALL_PORTS,
    ids=[label for _, _, label in ALL_PORTS],
)
def test_port_impl_has_all_protocol_methods(impl: object, port_protocol: type[Protocol], label: str) -> None:
    protocol_hints = get_type_hints(port_protocol, include_extras=True)
    protocol_member_names = set(dir(port_protocol))
    excluded = {"__init__", "__new__", "__class__", "__annotations__", "__dict__", "__weakref__"}
    protocol_methods = {
        name
        for name in protocol_member_names
        if not name.startswith("__") and callable(getattr(port_protocol, name, None)) and name not in excluded
    }
    if hasattr(port_protocol, "__abstractmethods__"):
        protocol_methods |= set(port_protocol.__abstractmethods__)

    impl_methods = {name for name in dir(impl) if not name.startswith("_") and callable(getattr(impl, name, None))}
    missing = protocol_methods - impl_methods
    assert not missing, (
        f"{label} 的实现 {type(impl).__name__} 缺少 Protocol 方法: {missing}"
    )


@pytest.mark.parametrize(
    ("impl", "port_protocol", "label"),
    ALL_PORTS,
    ids=[label for _, _, label in ALL_PORTS],
)
def test_port_impl_method_signatures_compatible(impl: object, port_protocol: type[Protocol], label: str) -> None:
    protocol_methods = {
        name: inspect.signature(m)
        for name, m in inspect.getmembers(port_protocol, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    impl_methods = {
        name: inspect.signature(m)
        for name, m in inspect.getmembers(impl, predicate=inspect.ismethod)
        if not name.startswith("_")
    }
    impl_func_methods = {
        name: inspect.signature(m)
        for name, m in inspect.getmembers(impl, predicate=inspect.isfunction)
        if not name.startswith("_") and name not in impl_methods
    }
    impl_methods.update(impl_func_methods)

    for name, protocol_sig in protocol_methods.items():
        if name not in impl_methods:
            continue
        impl_sig = impl_methods[name]
        protocol_params = [p for p in protocol_sig.parameters if p != "self"]
        impl_params = [p for p in impl_sig.parameters if p != "self"]
        assert len(protocol_params) == len(impl_params), (
            f"{label}.{name} 参数数量不匹配 Protocol: "
            f"protocol={protocol_params} impl={impl_params}"
        )


def test_core_facade_singleton_returns_core_facade_port() -> None:
    facade = get_core_facade()
    assert isinstance(facade, CoreFacadePort), "get_core_facade() 必须返回 CoreFacadePort 实例"
    assert isinstance(facade, CoreFacade), "get_core_facade() 必须返回 CoreFacade 默认实现"


def test_dynamic_bundle_singleton_contains_all_4_ports() -> None:
    bundle = get_dynamic_bundle()
    assert isinstance(bundle, DynamicPortBundle)
    assert isinstance(bundle.planning, PlanningPort)
    assert isinstance(bundle.collaboration, CollaborationPort)
    assert isinstance(bundle.semantic, SemanticPort)
    assert isinstance(bundle.intervention, InterventionPort)


def test_stable_dynamic_cross_layer_injection_respects_facade_only() -> None:
    facade = get_core_facade()
    bundle = get_dynamic_bundle()

    assert isinstance(bundle.planning, PlanningPort)
    assert not isinstance(bundle.planning, PermissionPort), (
        "动态域 Port 不能直接持有稳定域 Port 引用（必须通过 CoreFacade）"
    )
    assert isinstance(facade, CoreFacadePort)


@pytest.mark.asyncio
async def test_stable_port_runtime_behavior() -> None:
    facade = get_core_facade()
    assert facade.permission.check("agent1", "read_knowledge", "any") is True
    assert facade.permission.check("agent1", "delete_user_db", "user_db") is False

    ok = await facade.quota.check("test_agent", cost=10)
    assert ok is True
    await facade.quota.consume("test_agent", cost=5)
    ok2 = await facade.quota.check("test_agent", cost=10**9)
    assert ok2 is False

    lease = await facade.consistency.acquire_lease("resource1", "holder1", ttl=60)
    assert lease is True
    lease2 = await facade.consistency.acquire_lease("resource1", "holder2", ttl=60)
    assert lease2 is False


@pytest.mark.asyncio
async def test_dynamic_port_runtime_behavior() -> None:
    bundle = get_dynamic_bundle()
    plan = await bundle.planning.build_graph("plan a meeting", [{"slug": "cal_agent"}])
    assert plan is not None
    assert hasattr(plan, "nodes")

    intent = await bundle.semantic.classify_intent("plan my schedule")
    assert intent == "planning"

    agents = await bundle.semantic.match_agents({"subtask": "test"}, [{"slug": "a1"}, {"slug": "a2"}])
    assert len(agents) <= 3

    eval_result = await bundle.intervention.evaluate({"query": "test", "result": "code: def x(): pass"}, level="l1")
    assert "score" in eval_result
    assert eval_result["status"] in ("pass", "fail")