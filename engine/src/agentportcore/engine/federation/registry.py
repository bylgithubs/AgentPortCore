from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class FederationRegistry:
    """Federation远程Agent自注册+心跳.

    PG unified_runtime_config.federation JSONB统一存储
    PG→Redis Pub/Sub配置变更广播
    """

    HEARTBEAT_TIMEOUT_S = 30.0

    def __init__(
        self,
        pg_pool: Any | None = None,
        config_loader: Any | None = None,
        redis_client: Any | None = None,
    ) -> None:
        self.pg_pool = pg_pool
        self.cl = config_loader
        self.redis = redis_client
        self._agents: dict[str, dict[str, Any]] = {}
        self._heartbeat_tasks: dict[str, asyncio.Task] = {}

    async def start(self) -> None:
        await self._load_agents_from_pg()
        logger.info(f"[FederationRegistry] started with {len(self._agents)} agents")

    async def _load_agents_from_pg(self) -> None:
        if self.cl is not None:
            try:
                cfg = await self.cl.load_all()
                fed_cfg = cfg.get("federation", {})
                agents = fed_cfg.get("agents", [])
                if isinstance(agents, list):
                    for a in agents:
                        slug = a.get("slug")
                        if slug:
                            self._agents[slug] = {
                                **a,
                                "health": a.get("health", "online"),
                                "last_heartbeat": a.get("last_heartbeat", time.time()),
                            }
            except Exception as exc:
                logger.warning(f"[FederationRegistry] load from config_loader failed: {exc}")
                return

        if self.pg_pool is not None:
            try:
                async with self.pg_pool.acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT config_value->'agents' AS agents FROM unified_runtime_config "
                        "WHERE config_group = 'federation'"
                    )
                    if row and row["agents"]:
                        self._agents = {}
                        for a in row["agents"]:
                            slug = a.get("slug")
                            if slug:
                                self._agents[slug] = {
                                    **a,
                                    "health": a.get("health", "online"),
                                    "last_heartbeat": a.get("last_heartbeat", time.time()),
                                }
            except Exception as exc:
                logger.warning(f"[FederationRegistry] load from PG failed: {exc}")

    async def register(
        self,
        slug: str,
        endpoint: str,
        instance_id: str,
        capabilities: dict[str, Any] | None = None,
    ) -> None:
        """远程Agent自注册."""
        now = time.time()
        agent_info = {
            "slug": slug,
            "endpoint": endpoint,
            "instance_id": instance_id,
            "capabilities": capabilities or {},
            "health": "online",
            "registered_at": now,
            "last_heartbeat": now,
        }
        self._agents[slug] = agent_info

        await self._persist_to_pg()
        await self._publish_change("register", slug)
        logger.info(f"[FederationRegistry] registered: {slug} @ {endpoint}")

    async def heartbeat(self, slug: str) -> None:
        if slug in self._agents:
            self._agents[slug]["last_heartbeat"] = time.time()
            self._agents[slug]["health"] = "online"

    async def unregister(self, slug: str) -> None:
        self._agents.pop(slug, None)
        await self._persist_to_pg()
        await self._publish_change("unregister", slug)
        logger.info(f"[FederationRegistry] unregistered: {slug}")

    def get_online_agents(self) -> list[dict[str, Any]]:
        now = time.time()
        result = []
        for slug, info in self._agents.items():
            hb = info.get("last_heartbeat", 0)
            if now - hb < self.HEARTBEAT_TIMEOUT_S:
                result.append(info)
                info["health"] = "online"
            else:
                info["health"] = "offline"
        return result

    async def list_online(self) -> list[dict[str, Any]]:
        """异步包装 get_online_agents, 供 AgentFactory._resolve_subagents 调用."""
        return self.get_online_agents()

    def get_agent(self, slug: str) -> dict[str, Any] | None:
        return self._agents.get(slug)

    def is_online(self, slug: str) -> bool:
        now = time.time()
        info = self._agents.get(slug)
        if info is None:
            return False
        hb = info.get("last_heartbeat", 0)
        return now - hb < self.HEARTBEAT_TIMEOUT_S

    async def _persist_to_pg(self) -> None:
        if self.pg_pool is None:
            return
        try:
            agents_list = [
                {k: v for k, v in info.items() if k != "last_heartbeat" or True}
                for info in self._agents.values()
            ]
            async with self.pg_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO unified_runtime_config
                        (config_group, config_value, version)
                    VALUES ('federation', jsonb_build_object('agents', $1::jsonb), 1)
                    ON CONFLICT (config_group)
                    DO UPDATE SET config_value = jsonb_set(unified_runtime_config.config_value, '{agents}', $1::jsonb),
                                  version = unified_runtime_config.version + 1
                    """,
                    json.dumps(agents_list, default=str),
                )
        except Exception as exc:
            logger.warning(f"[FederationRegistry] persist to PG failed: {exc}")

    async def _publish_change(self, op: str, slug: str) -> None:
        if self.redis is None:
            return
        try:
            data = json.dumps({
                "group": "federation",
                "key": "agents",
                "op": op,
                "slug": slug,
                "_ts": time.time(),
            })
            await self.redis.publish("config_change", data)
        except Exception as exc:
            logger.debug(f"[FederationRegistry] publish failed: {exc}")