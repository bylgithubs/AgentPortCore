from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Optional

from loguru import logger

logger = logging.getLogger(__name__)

A2A_TIMEOUT = 60
A2A_POLL_INTERVAL = 2


class FederationRemoteClient:
    """FederationRemoteClient — A2A (Agent-to-Agent) 远程调用封装 (实施方案5.8).

    协议: JSON-RPC 2.0 over HTTP(S)
    - task/submit → 返回 task_id
    - task/get → 轮询直到 completed/failed/cancelled
    """

    def __init__(
        self,
        agent_config: dict[str, Any],
        http_client: Any | None = None,
    ) -> None:
        self.slug = agent_config["slug"]
        self.base_url = agent_config.get("base_url", "").rstrip("/")
        self.api_key = agent_config.get("api_key", "")
        self._client = http_client
        self._agent_config = agent_config

    async def _get_http(self) -> Any:
        if self._client is not None:
            return self._client
        import httpx
        self._client = httpx.AsyncClient(timeout=A2A_TIMEOUT)
        return self._client

    async def submit_task(
        self,
        task_type: str,
        input_data: dict[str, Any],
        caller_thread_id: Optional[str] = None,
    ) -> str:
        """A2A task/submit — 返回 task_id."""
        http = await self._get_http()
        payload = {
            "jsonrpc": "2.0",
            "method": "task/submit",
            "params": {
                "task_type": task_type,
                "input": input_data,
                "caller": caller_thread_id,
                "timeout_seconds": A2A_TIMEOUT,
            },
            "id": int(time.time() * 1000),
        }
        headers = {
            "Content-Type": "application/json",
            "X-A2A-Version": "1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            resp = await http.post(f"{self.base_url}/a2a", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise RuntimeError(f"A2A error: {data['error']}")
            return data["result"]["task_id"]
        except Exception as exc:
            logger.error(f"[FederationRemoteClient] submit_task {self.slug} failed: {exc}")
            raise

    async def poll_result(
        self, task_id: str, max_wait: int = A2A_TIMEOUT
    ) -> dict[str, Any]:
        """轮询远程Agent结果."""
        http = await self._get_http()
        deadline = time.time() + max_wait

        while time.time() < deadline:
            payload = {
                "jsonrpc": "2.0",
                "method": "task/get",
                "params": {"task_id": task_id},
                "id": int(time.time() * 1000),
            }
            try:
                resp = await http.post(f"{self.base_url}/a2a", json=payload)
                resp.raise_for_status()
                data = resp.json()
                if "error" in data:
                    raise RuntimeError(f"A2A poll error: {data['error']}")
                result = data["result"]
                status = result.get("status", "")
                if status in ("completed", "failed", "cancelled"):
                    return result
            except Exception as exc:
                logger.warning(f"[FederationRemoteClient] poll {self.slug}/{task_id} error: {exc}")

            await asyncio.sleep(A2A_POLL_INTERVAL)

        raise TimeoutError(f"Remote Agent {self.slug} task {task_id} timeout")

    async def execute(
        self,
        task_type: str,
        input_data: dict[str, Any],
        caller_thread_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """submit + poll 一体化."""
        task_id = await self.submit_task(task_type, input_data, caller_thread_id)
        logger.info(f"[Federation] {task_type} → {self.slug} (task_id={task_id})")
        return await self.poll_result(task_id)

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None


class FederationRouter:
    """FederationRouter — 本地SubAgent无法覆盖时自动路由到FederationRemoteClient (实施方案5.8).

    与 AgentFactory.create 协同: 如果 agent_config 有 base_url,
    用 FederationRemoteClient 包装, 否则本地 create_deep_agent.
    """

    def __init__(self, agents: list[dict[str, Any]] | None = None) -> None:
        self._clients: dict[str, FederationRemoteClient] = {}
        if agents:
            for a in agents:
                if a.get("base_url"):
                    self._clients[a["slug"]] = FederationRemoteClient(a)

    def update_agents(self, agents: list[dict[str, Any]]) -> None:
        new_clients: dict[str, FederationRemoteClient] = {}
        for a in agents:
            if a.get("base_url"):
                new_clients[a["slug"]] = self._clients.get(a["slug"], FederationRemoteClient(a))
        old = set(self._clients.keys()) - set(new_clients.keys())
        for slug in old:
            asyncio.create_task(self._clients[slug].close())
        self._clients = new_clients
        logger.info(f"[FederationRouter] updated {len(self._clients)} remote agents")

    async def execute(
        self,
        slug: str,
        task_type: str,
        input_data: dict[str, Any],
        caller_thread_id: Optional[str] = None,
        **kw: Any,
    ) -> Optional[dict[str, Any]]:
        """路由执行: 有远程client则走A2A, 无则返回None让调用方fallback到本地."""
        client = self._clients.get(slug)
        if not client:
            return None
        try:
            return await client.execute(task_type, input_data, caller_thread_id)
        except Exception as exc:
            logger.error(f"[FederationRouter] remote {slug} failed: {exc}")
            return {"status": "failed", "error": str(exc), "slug": slug}

    def has_remote(self, slug: str) -> bool:
        return slug in self._clients

    def get_client(self, slug: str) -> Optional[FederationRemoteClient]:
        return self._clients.get(slug)

    async def close_all(self) -> None:
        for c in self._clients.values():
            await c.close()
        self._clients.clear()