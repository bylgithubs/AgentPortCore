"""Port-Adapter 合约验证测试

六边形架构铁律②：所有 Protocol 必须过契约测试

三重验证：
  ① isinstance() 运行时检查 — adapter 必须是 Protocol 子类实例
  ② 方法存在性检查 — adapter 必须拥有 Protocol 所有公开方法
  ③ 方法签名兼容性 — adapter 方法参数必须与 Protocol 一致
"""

from __future__ import annotations

import inspect

import pytest
from agenthexcore.contracts.collaboration import CollaborationPort
from agenthexcore.contracts.dag_session import DagSessionPort
from agenthexcore.contracts.engine import EnginePort
from agenthexcore.contracts.reconciler import ReconcilerPort
from agenthexcore.contracts.token_governor import TokenGovernorPort
from agenthexcore.engine.application.collaboration_adapter import BoundedCollaborationAdapter
from agenthexcore.engine.application.dag_session_adapter import DagSessionAdapter
from agenthexcore.engine.application.engine_port_adapter import EnginePortAdapter
from agenthexcore.engine.application.reconciler_adapter import ReconcilerAdapter
from agenthexcore.engine.application.token_governor_adapter import TokenGovernorAdapter

ADAPTER_PORT_MAP: list[tuple[type, type]] = [
    (EnginePortAdapter, EnginePort),
    (TokenGovernorAdapter, TokenGovernorPort),
    (ReconcilerAdapter, ReconcilerPort),
    (DagSessionAdapter, DagSessionPort),
    (BoundedCollaborationAdapter, CollaborationPort),
]


@pytest.mark.parametrize(
    ("adapter_cls", "port_cls"),
    ADAPTER_PORT_MAP,
    ids=[f"{a.__name__}<:{p.__name__}" for a, p in ADAPTER_PORT_MAP],
)
def test_adapter_conforms_to_port_protocol(adapter_cls: type, port_cls: type) -> None:
    instance = adapter_cls()
    assert isinstance(instance, port_cls), f"{adapter_cls.__name__} 未通过 {port_cls.__name__} Protocol 运行时检查"


@pytest.mark.parametrize(
    ("adapter_cls", "port_cls"),
    ADAPTER_PORT_MAP,
    ids=[f"{a.__name__}<:{p.__name__}" for a, p in ADAPTER_PORT_MAP],
)
def test_adapter_has_all_port_methods(adapter_cls: type, port_cls: type) -> None:
    port_public = {m for m in dir(port_cls) if not m.startswith("_")}
    adapter_public = {m for m in dir(adapter_cls) if not m.startswith("_")}
    missing = port_public - adapter_public
    assert not missing, f"{adapter_cls.__name__} 缺少 Port 方法: {missing}"


@pytest.mark.parametrize(
    ("adapter_cls", "port_cls"),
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
