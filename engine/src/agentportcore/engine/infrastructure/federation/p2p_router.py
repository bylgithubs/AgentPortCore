from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx
from loguru import logger


@dataclass
class P2PRoute:
    agent_id: str
    mode: str = "local"
    peer_endpoint: str = ""
    peer_name: str = ""
    latency_ms: float = 0.0


@dataclass
class P2PStats:
    enabled: bool = False
    local_routes: int = 0
    peer_routes: int = 0
    peer_invokes_total: int = 0
    peer_invokes_failed: int = 0
    routing_latency_ms_p50: float = 0.0


class P2PRouter:
    """P2P 对等编排路由器。

    决策流程:
        request → local_agents 命中? → YES → 本地队列 (mode=local)
                                    → NO  → federation_registry 查远程 peer 命中?
                                              → YES → 直接委托 peer (mode=peer)
                                              → NO  → fallback 本地队列 (让 scheduler 排队等待)

    不侵入 scheduler，只是在 submit_run 前做路由决策。
    """

    def __init__(self) -> None:
        self._enabled = False
        self._client: httpx.AsyncClient | None = None
        self._invokes_total = 0
        self._invokes_failed = 0
        self._routing_latencies: list[float] = []
        self._peer_cache: dict[str, str] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def start(self) -> None:
        try:
            from agentportcore.engine.config.settings import get_settings

            s = get_settings()
            self._enabled = getattr(s, "federation_delegation_enabled", False) and getattr(
                s, "federation_enabled", False
            )
        except Exception:
            self._enabled = False

        if self._enabled:
            self._client = httpx.AsyncClient(timeout=60.0)
            logger.info("P2PRouter enabled (peer-to-peer agent routing)")
        else:
            logger.debug("P2PRouter disabled")

    async def stop(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def list_local_agents(self) -> set[str]:
        try:
            from agentportcore.engine.agents.registry import agent_registry

            return {a.get("agent_id", "") for a in agent_registry.get_all() if a.get("agent_id")}
        except Exception:
            return set()

    async def route(self, agent_id: str) -> P2PRoute:
        """为给定 agent_id 做路由决策。"""
        t0 = time.perf_counter()

        local_agents = self.list_local_agents()
        if agent_id in local_agents:
            self._record_latency((time.perf_counter() - t0) * 1000)
            return P2PRoute(agent_id=agent_id, mode="local")

        peer = await self._find_peer(agent_id)
        if peer:
            self._record_latency((time.perf_counter() - t0) * 1000)
            return P2PRoute(
                agent_id=agent_id,
                mode="peer",
                peer_endpoint=peer["endpoint"],
                peer_name=peer.get("name", peer["endpoint"]),
            )

        self._record_latency((time.perf_counter() - t0) * 1000)
        return P2PRoute(agent_id=agent_id, mode="local")

    async def _find_peer(self, agent_id: str) -> dict[str, Any] | None:
        if agent_id in self._peer_cache:
            return {"endpoint": self._peer_cache[agent_id], "name": agent_id}

        try:
            from agentportcore.engine.infrastructure.federation import registry

            agents = registry.list_agents(available_only=True)
            for a in agents:
                if a.name == agent_id or agent_id in a.agent_id or agent_id in a.tags:
                    self._peer_cache[agent_id] = a.endpoint
                    return {"endpoint": a.endpoint, "name": a.name}
        except Exception:
            pass

        try:
            from agentportcore.engine.protocol.a2a import a2a_service

            cards = a2a_service.list_agent_cards()
            for card in cards:
                if card.get("name") == agent_id:
                    ep = card.get("endpoint", "")
                    if ep:
                        self._peer_cache[agent_id] = ep
                        return {"endpoint": ep, "name": card.get("name", "")}
        except Exception:
            pass

        return None

    async def invoke_peer(
        self,
        peer_endpoint: str,
        agent_id: str,
        query: str | None = None,
        *,
        messages: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """直接委托 peer 执行（绕过本地 scheduler 队列）。"""
        self._invokes_total += 1

        if not self._client:
            self._invokes_failed += 1
            return {"success": False, "error": "P2PRouter not initialized", "mode": "peer"}

        payload = {
            "agent_id": agent_id,
            "query": query,
            "messages": messages,
            "context": context or {},
            "p2p_origin": True,
        }

        endpoint = peer_endpoint
        if endpoint.endswith("/a2a"):
            endpoint = endpoint.replace("/a2a", "/api/runs")

        t0 = time.perf_counter()
        try:
            resp = await self._client.post(endpoint, json=payload)
            dt = (time.perf_counter() - t0) * 1000

            if resp.status_code == 200:
                body = resp.json()
                self._record_success()
                return {
                    "success": True,
                    "mode": "peer",
                    "peer_endpoint": peer_endpoint,
                    "latency_ms": round(dt, 1),
                    "result": body,
                }
            self._invokes_failed += 1
            return {"success": False, "error": f"HTTP {resp.status_code}", "mode": "peer", "latency_ms": round(dt, 1)}
        except httpx.TimeoutException:
            self._invokes_failed += 1
            return {"success": False, "error": "timeout", "mode": "peer"}
        except Exception as exc:
            self._invokes_failed += 1
            return {"success": False, "error": str(exc), "mode": "peer"}

    def _record_latency(self, ms: float) -> None:
        self._routing_latencies.append(ms)
        if len(self._routing_latencies) > 1000:
            self._routing_latencies = self._routing_latencies[-500:]

    def _record_success(self) -> None:
        try:
            from agentportcore.engine.infrastructure.observability.metrics import metrics

            metrics.incr("p2p_invoke_success")
        except Exception:
            pass

    def stats(self) -> P2PStats:
        local_count = len(self.list_local_agents())
        peer_count = len(self._peer_cache)

        p50 = 0.0
        if self._routing_latencies:
            sorted_lat = sorted(self._routing_latencies)
            p50 = sorted_lat[len(sorted_lat) // 2]

        return P2PStats(
            enabled=self._enabled,
            local_routes=local_count,
            peer_routes=peer_count,
            peer_invokes_total=self._invokes_total,
            peer_invokes_failed=self._invokes_failed,
            routing_latency_ms_p50=round(p50, 3),
        )


p2p_router = P2PRouter()
