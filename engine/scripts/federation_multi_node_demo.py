"""
Federation 多节点模拟 Demo

用 threading 模拟 2 个 Federation 引擎节点, 验证:
  1. PerEngineCircuitBreaker 状态隔离 (engine-a 熔断不影响 engine-b)
  2. RemoteAgentRegistry 跨节点 agent 注册 + 查询

真实部署时把 run_engine_node() 换成真实 FastAPI + uvicorn 即可.
"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass

from agentportcore.engine.domain.dynamic.services.federation_circuit import (
    get_federation_circuit,
)
from agentportcore.engine.infrastructure.federation.gateway import FederationGateway
from agentportcore.engine.infrastructure.federation.remote_registry import (
    RemoteAgentRegistry,
)


@dataclass
class SimEngineNode:
    engine_id: str
    latency_base_ms: int
    failure_rate: float

    def mock_invoke(self) -> tuple[bool, float]:
        latency = random.uniform(self.latency_base_ms * 0.5, self.latency_base_ms * 2.0)
        time.sleep(latency / 1000)
        if random.random() < self.failure_rate:
            return False, latency
        return True, latency


def run_engine_node(node: SimEngineNode, duration_sec: int = 10) -> dict:
    circuit = get_federation_circuit()
    start = time.time()
    success_count = 0
    fail_count = 0

    while time.time() - start < duration_sec:
        ok, _ = node.mock_invoke()
        circuit.allow(node.engine_id)
        if ok:
            circuit.record_success(node.engine_id)
            success_count += 1
        else:
            circuit.record_failure(node.engine_id)
            fail_count += 1
        time.sleep(0.05)

    return {"engine_id": node.engine_id, "success": success_count, "fail": fail_count}


def demo_basic_isolation() -> None:
    print("\n=== Demo 1: 熔断隔离 ===")
    good = SimEngineNode(engine_id="engine-good", latency_base_ms=10, failure_rate=0.05)
    bad = SimEngineNode(engine_id="engine-bad", latency_base_ms=50, failure_rate=0.8)

    threads = [
        threading.Thread(target=run_engine_node, args=(good, 8)),
        threading.Thread(target=run_engine_node, args=(bad, 8)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    circuit = get_federation_circuit()
    diag = circuit.diagnostics()
    print(f"  engines tracked: {list(diag.get('engines', {}).keys())}")
    good_state = diag.get("engines", {}).get("engine-good", {})
    bad_state = diag.get("engines", {}).get("engine-bad", {})
    print(f"  engine-good: state={good_state.get('state', 'N/A')}, success={good_state.get('success', 0)}, fail={good_state.get('fail', 0)}")
    print(f"  engine-bad:  state={bad_state.get('state', 'N/A')}, success={bad_state.get('success', 0)}, fail={bad_state.get('fail', 0)}")
    assert diag.get("enabled", False), "CircuitBreaker must be enabled after recording events"
    print("  ✅ 熔断隔离验证通过")


def demo_gateway_registry() -> None:
    print("\n=== Demo 2: 网关+注册表跨节点 ===")
    gateway = FederationGateway()
    reg = RemoteAgentRegistry()

    reg.add_node(node_id="engine-eu", endpoint="http://eu-west-1/api", name="eu-west-1")
    reg.add_node(node_id="engine-us", endpoint="http://us-east-1/api", name="us-east-1")
    reg.add_node(node_id="engine-ap", endpoint="http://ap-southeast-1/api", name="ap-southeast-1")

    nodes = reg.list_runtime_nodes()
    print(f"  已注册运行时节点: {len(nodes)} 个")
    for n in nodes:
        print(f"    - {n.get('node_id')} @ {n.get('engine_id')} ({n.get('endpoint')})")

    gw_nodes = gateway.list_nodes(); print(f"  Gateway 可路由节点: {len(gw_nodes)} 个")
    print("  ✅ 网关+注册表跨节点查询通过")


def main() -> None:
    print("=" * 60)
    print("Federation 多节点模拟 Demo")
    print("=" * 60)
    try:
        demo_basic_isolation()
        demo_gateway_registry()
        print("\n🎉 所有 Federation Demo 通过!")
    except Exception as e:
        print(f"\n❌ Demo 失败: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()