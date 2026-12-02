from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentportcore.engine.infrastructure.federation.remote_registry import (
    DiscoveredAgent,
    RemoteAgentRegistry,
    registry,
)
from loguru import logger


@dataclass
class FederationStats:
    enabled: bool
    endpoints_configured: int
    agents_discovered: int
    agents_available: int
    remote_calls_total: int = 0
    remote_calls_failed: int = 0


class FederationGateway:
    """Federation 统一入口。"""

    def __init__(self) -> None:
        self._registry = registry
        self._calls_total = 0
        self._calls_failed = 0

    @property
    def registry(self) -> RemoteAgentRegistry:
        return self._registry

    @property
    def enabled(self) -> bool:
        return self._registry.enabled

    def stats(self) -> FederationStats:
        """聚合联邦网关统计（供 /v1/federation/stats 运维端点使用）."""
        nodes = self.list_nodes()
        try:
            discovered = self.list_agents(available_only=False)
        except Exception:
            discovered = []
        try:
            available = self.list_agents(available_only=True)
        except Exception:
            available = []
        return FederationStats(
            enabled=self.enabled,
            endpoints_configured=len(nodes),
            agents_discovered=len(discovered),
            agents_available=len(available),
            remote_calls_total=self._calls_total,
            remote_calls_failed=self._calls_failed,
        )

    async def start(self) -> None:
        await self._registry.start()
        if self._registry.enabled:
            await self._registry.discover_once()
            logger.info("FederationGateway started with {} remote agents", self._registry.agent_count)

    async def stop(self) -> None:
        await self._registry.stop()

    def list_agents(self, *, available_only: bool = True) -> list[DiscoveredAgent]:
        return self._registry.list_agents(available_only=available_only)

    def get_agent(self, agent_id: str) -> DiscoveredAgent | None:
        return self._registry.get_agent(agent_id)

    def list_nodes(self) -> list[dict[str, Any]]:
        return self._registry.list_nodes()

    def add_node(
        self, node_id: str, endpoint: str, name: str | None = None, api_key: str | None = None
    ) -> dict[str, Any]:
        return self._registry.add_node(node_id, endpoint, name=name, api_key=api_key)

    def remove_node(self, node_id: str) -> bool:
        return self._registry.remove_node(node_id)

    async def discover(self) -> dict[str, int]:
        return await self._registry.discover_once()

    async def invoke(
        self,
        agent_id: str,
        query: str | None = None,
        *,
        messages: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        timeout_ms: int = 60_000,
        dag_provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._calls_total += 1

        engine_id = self._extract_engine_id(agent_id, context)
        cb = self._get_v2_circuit_breaker()
        if cb is not None and cb.is_open(engine_id):
            self._calls_failed += 1
            return {"success": False, "error": f"circuit breaker OPEN for engine={engine_id}", "agent_id": agent_id}

        invoke_ctx: dict[str, Any] = dict(context or {})
        if dag_provenance:
            invoke_ctx["dag_provenance"] = dag_provenance
            invoke_ctx["engine_id"] = engine_id

        try:
            result = await self._registry.invoke(
                agent_id, query, messages=messages, context=invoke_ctx, timeout_ms=timeout_ms,
            )
            if result.get("success"):
                if cb is not None:
                    await cb.record_success(engine_id)
            else:
                self._calls_failed += 1
                if cb is not None:
                    await cb.record_failure(engine_id)
            return result
        except Exception as exc:
            self._calls_failed += 1
            if cb is not None:
                await cb.record_failure(engine_id)
            return {"success": False, "error": str(exc), "agent_id": agent_id}

    @staticmethod
    def _get_v2_circuit_breaker() -> Any | None:
        try:
            from agentportcore.engine.domain.dynamic.services.federation_circuit_v2 import (
                FederationCircuitBreakerV2,
            )
            return FederationCircuitBreakerV2.instance()
        except Exception:
            return None


    @staticmethod
    def _extract_engine_id(agent_id: str, context: dict[str, Any] | None) -> str:
        if context and isinstance(context, dict):
            eid = context.get("engine_id") or context.get("federation_engine_id")
            if eid:
                return str(eid)
        if "_" in agent_id:
            parts = agent_id.split("_")
            if parts[0] in ("engine", "federated") and len(parts) >= 2:
                return parts[1]
        return "default"

    # ── Phase 14: FederationCircuit V2 async 集成 ──────────────

    async def invoke_health_probe(
        self, engine_id: str, *, timeout_ms: int = 2_000,
    ) -> dict[str, Any]:
        """Phase 14: 轻量级健康探测 (用于 HALF_OPEN 自动恢复)."""
        try:
            nodes = self._registry.list_nodes()
            target = None
            for node in nodes:
                if node.get("node_id") == engine_id or node.get("name", "").lower() == engine_id.lower():
                    target = node
                    break
            if target is None and nodes:
                target = nodes[0]
            if target is None:
                return {"reachable": False, "latency_ms": 0, "error": f"engine {engine_id} not in registry"}
            endpoint = target.get("endpoint", "")
            import time as _time
            import urllib.error
            import urllib.request
            start = _time.time()
            try:
                req = urllib.request.Request(f"{endpoint.rstrip('/')}/health", method="GET")
                with urllib.request.urlopen(req, timeout=timeout_ms / 1000) as resp:
                    latency = (_time.time() - start) * 1000
                    return {"reachable": True, "latency_ms": round(latency, 2), "status_code": resp.status}
            except urllib.error.URLError as exc:
                latency = (_time.time() - start) * 1000
                return {"reachable": False, "latency_ms": round(latency, 2), "error": str(exc)}
            except Exception as exc:
                latency = (_time.time() - start) * 1000
                return {"reachable": False, "latency_ms": round(latency, 2), "error": str(exc)}
        except Exception as exc:
            return {"reachable": False, "latency_ms": 0, "error": str(exc)}

    async def invoke_snapshot(
        self, engine_id: str, *, timeout_ms: int = 5_000,
    ) -> dict[str, Any]:
        """Phase 14: 抓取远端 Engine 执行状态快照 (熔断时调用)."""
        probe = await self.invoke_health_probe(engine_id, timeout_ms=timeout_ms)
        if not probe.get("reachable"):
            return {
                "success": False, "engine_id": engine_id,
                "error": f"engine unreachable during snapshot: {probe.get('error')}",
                "captured_at": __import__("time").time(),
            }
        return {"success": True, "engine_id": engine_id, "probe": probe, "captured_at": __import__("time").time()}


gateway = FederationGateway()
