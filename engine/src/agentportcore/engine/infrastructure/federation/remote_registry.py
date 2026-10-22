from __future__ import annotations

import asyncio
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from agentportcore.engine.config.settings import get_settings
from loguru import logger


@dataclass
class DiscoveredAgent:
    agent_id: str
    name: str
    description: str
    endpoint: str
    version: str = "1.0.0"
    skills: list[dict[str, Any]] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    remote_endpoint: str = ""
    discovered_at: float = field(default_factory=time.time)
    last_seen_at: float = field(default_factory=time.time)
    is_available: bool = True
    response_time_ms: float = 0.0


class RemoteAgentRegistry:
    """远程 Agent 发现 & 注册中心。

    后台扫描 settings.federation_endpoints 中配置的远程 AgentPortCore 实例，
    拉取 /a2a/.well-known/agent.json 和 /a2a/agents，缓存所有远程 Agent。
    """

    def __init__(self) -> None:
        self._agents: dict[str, DiscoveredAgent] = {}
        self._scan_task: asyncio.Task | None = None
        self._running = False
        self._client: httpx.AsyncClient | None = None
        self._scan_interval: float = 30.0
        self._lock = asyncio.Lock()
        self._runtime_nodes: dict[str, dict[str, Any]] = {}

    def add_node(
        self, node_id: str, endpoint: str, name: str | None = None, api_key: str | None = None
    ) -> dict[str, Any]:
        node = {
            "node_id": node_id,
            "name": name or node_id.split("//")[-1].split("/")[0],
            "endpoint": endpoint,
            "api_key": api_key,
            "online": False,
            "agent_count": 0,
            "capabilities": [],
            "last_seen_at": None,
            "added_at": time.time(),
            "runtime": True,
        }
        self._runtime_nodes[node_id] = node
        return node

    def remove_node(self, node_id: str) -> bool:
        return self._runtime_nodes.pop(node_id, None) is not None

    def list_runtime_nodes(self) -> list[dict[str, Any]]:
        return list(self._runtime_nodes.values())

    @property
    def enabled(self) -> bool:
        s = get_settings()
        return s.federation_enabled and bool(s.federation_endpoints)

    @property
    def agent_count(self) -> int:
        return len(self._agents)

    def list_agents(self, *, available_only: bool = True) -> list[DiscoveredAgent]:
        if not available_only:
            return list(self._agents.values())
        return [a for a in self._agents.values() if a.is_available]

    def get_agent(self, agent_id: str) -> DiscoveredAgent | None:
        return self._agents.get(agent_id)

    def list_nodes(self) -> list[dict[str, Any]]:
        from agentportcore.engine.config.settings import get_settings

        s = get_settings()
        seen_endpoints: dict[str, dict[str, Any]] = {}

        for ep in s.federation_endpoints:
            seen_endpoints[ep] = {
                "node_id": ep,
                "name": ep.split("//")[-1].split("/")[0],
                "endpoint": ep,
                "online": False,
                "agent_count": 0,
                "capabilities": [],
                "last_seen_at": None,
                "runtime": False,
            }

        for node in self._runtime_nodes.values():
            ep = node["endpoint"]
            if ep not in seen_endpoints:
                seen_endpoints[ep] = {
                    "node_id": node["node_id"],
                    "name": node["name"],
                    "endpoint": ep,
                    "online": False,
                    "agent_count": 0,
                    "capabilities": [],
                    "last_seen_at": None,
                    "runtime": True,
                }

        for agent in self._agents.values():
            ep = agent.remote_endpoint or agent.endpoint
            if ep not in seen_endpoints:
                seen_endpoints[ep] = {
                    "node_id": ep,
                    "name": ep.split("//")[-1].split("/")[0],
                    "endpoint": ep,
                    "online": agent.is_available,
                    "agent_count": 0,
                    "capabilities": [],
                    "last_seen_at": agent.last_seen_at,
                    "runtime": False,
                }
            seen_endpoints[ep]["online"] = seen_endpoints[ep]["online"] or agent.is_available
            seen_endpoints[ep]["agent_count"] += 1
            seen_endpoints[ep]["last_seen_at"] = max(seen_endpoints[ep]["last_seen_at"] or 0, agent.last_seen_at)

        result = list(seen_endpoints.values())
        for n in result:
            if n["last_seen_at"]:
                import time as _t

                n["online"] = (_t.time() - n["last_seen_at"]) < 120
        return result

    async def start(self) -> None:
        if self._running or not self.enabled:
            return
        self._running = True
        self._client = httpx.AsyncClient(timeout=10.0)
        self._scan_task = safe_create_task(self._scan_loop())
        logger.info("RemoteAgentRegistry started (endpoints={})", len(get_settings().federation_endpoints))

    async def stop(self) -> None:
        self._running = False
        if self._scan_task:
            self._scan_task.cancel()
            self._scan_task = None
        if self._client:
            await self._client.aclose()
            self._client = None
        logger.info("RemoteAgentRegistry stopped")

    async def discover_once(self) -> dict[str, int]:
        s = get_settings()
        results: dict[str, int] = {}
        for endpoint in s.federation_endpoints:
            count = await self._scan_endpoint(endpoint)
            results[endpoint] = count
        return results

    async def _scan_loop(self) -> None:
        while self._running:
            try:
                await self.discover_once()
            except Exception as exc:
                logger.warning(f"RemoteAgentRegistry scan error: {exc}")
            await asyncio.sleep(self._scan_interval)

    async def _scan_endpoint(self, endpoint: str) -> int:
        if not self._client:
            return 0
        ep = endpoint.rstrip("/")
        added = 0

        try:
            resp = await self._client.get(f"{ep}/a2a/.well-known/agent.json")
            if resp.status_code == 200:
                card = resp.json()
                agent = DiscoveredAgent(
                    agent_id=card.get("name", ep.split("/")[-1]),
                    name=card.get("name", "remote"),
                    description=card.get("description", ""),
                    endpoint=card.get("endpoint", f"{ep}/a2a"),
                    version=card.get("version", "1.0.0"),
                    skills=card.get("skills", []),
                    tags=[s.get("id", "") for s in card.get("skills", []) if s.get("id")],
                    remote_endpoint=ep,
                    is_available=True,
                )
                async with self._lock:
                    self._agents[agent.agent_id] = agent
                added += 1
        except Exception:
            pass

        try:
            resp = await self._client.get(f"{ep}/a2a/agents")
            if resp.status_code == 200:
                data = resp.json()
                for card in data.get("agents", []):
                    aid = card.get("name", "")
                    if not aid:
                        continue
                    agent = DiscoveredAgent(
                        agent_id=f"{ep.split('//')[-1].split('/')[0]}/{aid}",
                        name=aid,
                        description=card.get("description", ""),
                        endpoint=card.get("endpoint", f"{ep}/a2a"),
                        version=card.get("version", "1.0.0"),
                        skills=card.get("skills", []),
                        tags=[s.get("id", "") for s in card.get("skills", []) if s.get("id")],
                        remote_endpoint=ep,
                        last_seen_at=time.time(),
                        is_available=True,
                    )
                    async with self._lock:
                        self._agents[agent.agent_id] = agent
                    added += 1
        except Exception:
            pass

        return added

    async def invoke(
        self,
        agent_id: str,
        query: str | None = None,
        *,
        messages: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        timeout_ms: int = 60_000,
    ) -> dict[str, Any]:
        agent = self._agents.get(agent_id)
        if not agent:
            raise ValueError(f"Remote agent not found: {agent_id}")
        if not self._client:
            raise RuntimeError("Registry client not initialized")

        endpoint = agent.endpoint
        if not endpoint.endswith("/a2a"):
            endpoint = endpoint.rstrip("/") + "/a2a"

        if query and not messages:
            messages = [{"role": "user", "content": query}]

        parts: list[dict[str, Any]] = []
        for msg in messages or []:
            parts.append({"text": msg.get("content", "")})

        payload = {
            "jsonrpc": "2.0",
            "id": f"invoke-{agent_id}-{int(time.time() * 1000)}",
            "method": "message/send",
            "params": {
                "message": {"role": "user", "parts": parts},
                "metadata": context or {},
            },
        }

        t0 = time.perf_counter()
        try:
            resp = await self._client.post(endpoint, json=payload, timeout=timeout_ms / 1000)
            dt = (time.perf_counter() - t0) * 1000
            if resp.status_code != 200:
                return {
                    "success": False,
                    "error": f"HTTP {resp.status_code}",
                    "agent_id": agent_id,
                    "latency_ms": round(dt, 1),
                }
            body = resp.json()
            result = body.get("result", body)
            agent.response_time_ms = round(dt, 1)
            agent.last_seen_at = time.time()
            agent.is_available = True
            return {
                "success": True,
                "agent_id": agent_id,
                "task_id": result.get("id"),
                "output": result.get("output"),
                "status": result.get("status", {}).get("state"),
                "latency_ms": round(dt, 1),
            }
        except httpx.TimeoutException:
            return {"success": False, "error": "timeout", "agent_id": agent_id}
        except Exception as exc:
            agent.is_available = False
            return {"success": False, "error": str(exc), "agent_id": agent_id}


registry = RemoteAgentRegistry()
