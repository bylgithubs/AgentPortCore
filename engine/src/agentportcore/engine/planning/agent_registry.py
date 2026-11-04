from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from loguru import logger
from sqlalchemy import text as sql_text


class AgentRegistry:
    """Agent 能力动态注册中心 — PostgreSQL 主存 + 内存缓存 (Redis 可选加速).

    设计原则:
    - Agent 能力、系统 Prompt、模型配置全部存 PG agent_capabilities 表
    - 5min TTL 内存缓存, 热更新改 PG 后下次查询自动生效 (零重启)
    - Redis 不可用时 fallback 直查 PG
    - Agent subgraph 复用现有 BaseAgent.get_graph(), 零侵入
    """

    _instance: AgentRegistry | None = None
    _lock = asyncio.Lock()

    def __new__(cls, *args: Any, **kwargs: Any) -> AgentRegistry:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(
        self,
        redis_client: Any | None = None,
        ttl: int = 300,
    ) -> None:
        if hasattr(self, "_initialized"):
            return
        self._redis = redis_client
        self._ttl = ttl
        self._cache: list[dict[str, Any]] = []
        self._loaded_at = 0.0
        self._compiled: dict[str, Any] = {}
        self._initialized = True
        self._fallback_classes: dict[str, type] = self._discover_baseagent_subclasses()
        self._alias_map: dict[str, str] = {
            "researcher": "DeepResearcherAgent",
            "ResearcherAgent": "DeepResearcherAgent",
            "deep_researcher": "DeepResearcherAgent",
            "critic": "CriticAgent",
            "risk_assessor": "RiskAssessorAgent",
            "legal": "LegalReviewerAgent",
            "chatbot": "ChatbotAgent",
        }

    def _discover_baseagent_subclasses(self) -> dict[str, type]:
        import importlib
        import pkgutil
        import agentportcore.engine.agents as agents_pkg
        from agentportcore.engine.agents.base import BaseAgent

        for _importer, modname, _ispkg in pkgutil.walk_packages(agents_pkg.__path__, prefix="agentportcore.engine.agents."):
            try:
                importlib.import_module(modname)
            except Exception:
                pass

        result: dict[str, type] = {}
        for cls in BaseAgent.__subclasses__():
            slug = cls.id if hasattr(cls, "id") else cls.__name__
            result[slug] = cls
            result[cls.__name__] = cls
        logger.debug(f"[AgentRegistry] discovered {len(result)} BaseAgent subclasses as fallback")
        return result

    async def _ensure_loaded(self) -> None:
        now = time.monotonic()
        if self._cache and (now - self._loaded_at) < self._ttl:
            return

        cached = await self._try_redis_get()
        if cached is not None:
            self._cache = cached
            self._loaded_at = now
            return

        pg_result = await self._try_pg_query()
        if pg_result is not None:
            self._cache = pg_result
            self._loaded_at = now
            await self._try_redis_set(pg_result)
            return

        self._cache = self._fallback_from_baseagent()
        self._loaded_at = now
        if not self._cache:
            logger.warning("[AgentRegistry] PG + Redis both unavailable and no BaseAgent subclasses found")

    async def _try_redis_get(self) -> list[dict[str, Any]] | None:
        if not self._redis:
            return None
        try:
            raw = await self._redis.get("agent_capabilities:v3")
            if raw:
                return json.loads(raw)
        except Exception as exc:
            logger.debug(f"[AgentRegistry] redis get failed: {exc}")
        return None

    async def _try_redis_set(self, data: list[dict[str, Any]]) -> None:
        if not self._redis:
            return
        try:
            await self._redis.setex(
                "agent_capabilities:v3",
                self._ttl,
                json.dumps(data, default=str),
            )
        except Exception as exc:
            logger.debug(f"[AgentRegistry] redis set failed: {exc}")

    async def _try_pg_query(self) -> list[dict[str, Any]] | None:
        try:
            from agentportcore.engine.application.deps import db_manager

            items = []
            async with db_manager.read_session() as session:
                result = await session.execute(
                    sql_text(
                        "SELECT slug, name, description, domain, tags, tools, "
                        "capabilities, max_concurrency, avg_latency_ms, success_rate, load, active "
                        "FROM agent_capabilities WHERE active = true ORDER BY slug"
                    )
                )
                for row in result:
                    row_dict = row._asdict() if hasattr(row, "_asdict") else dict(row._mapping)
                    caps = row_dict.get("capabilities")
                    if isinstance(caps, str):
                        try:
                            row_dict["capabilities"] = json.loads(caps)
                        except Exception:
                            row_dict["capabilities"] = {}
                    items.append(row_dict)
            if items:
                return items
            return None
        except Exception as exc:
            logger.debug(f"[AgentRegistry] PG query failed: {exc}")
            return None

    def _fallback_from_baseagent(self) -> list[dict[str, Any]]:
        from agentportcore.engine.agents.base import BaseAgent

        result = []
        for cls in BaseAgent.__subclasses__():
            try:
                inst = cls()
                result.append({
                    "slug": cls.id if hasattr(cls, "id") else cls.__name__,
                    "name": inst.name if hasattr(inst, "name") else cls.__name__,
                    "description": inst.description if hasattr(inst, "description") else "",
                    "domain": "general",
                    "tags": [],
                    "tools": [],
                    "capabilities": {},
                    "max_concurrency": 10,
                    "avg_latency_ms": 0,
                    "success_rate": 1.0,
                    "load": 0,
                    "active": True,
                })
            except Exception:
                continue
        return result

    async def get_all_active(self) -> list[dict[str, Any]]:
        async with self._lock:
            await self._ensure_loaded()
        return list(self._cache)

    async def get_all_slugs(self) -> list[str]:
        items = await self.get_all_active()
        return [i["slug"] for i in items]

    async def format_for_prompt(self) -> str:
        items = await self.get_all_active()
        if not items:
            return "  (no agents registered)"
        lines = []
        for item in items:
            caps = item.get("capabilities", {})
            if isinstance(caps, dict):
                cap_str = ", ".join(str(k) for k in list(caps.keys())[:5]) or str(caps)
            else:
                cap_str = str(caps)
            lines.append(f"  - {item['slug']}: {item['name']} (capabilities: {cap_str})")
            if item.get("description"):
                lines.append(f"    → {item['description']}")
        return "\n".join(lines)

    def _resolve_alias(self, slug: str) -> str:
        if slug in self._fallback_classes:
            return slug
        if slug in self._alias_map:
            return self._alias_map[slug]
        return slug

    async def get_compiled_graph(self, agent_slug: str) -> Any:
        agent_slug = self._resolve_alias(agent_slug)
        if agent_slug in self._compiled:
            return self._compiled[agent_slug]

        cls = self._fallback_classes.get(agent_slug)
        if cls is None:
            slug_to_class = {
                v.id if hasattr(v, "id") else k: v
                for k, v in self._fallback_classes.items()
            }
            cls = slug_to_class.get(agent_slug)
        if cls is None:
            raise ValueError(
                f"Agent '{agent_slug}' not found. "
                f"Available: {list(self._fallback_classes.keys())}"
            )

        instance = cls()
        instance = cls()
        graph = await instance.get_graph({"is_subagent": False, "subagent_depth": 0})
        logger.debug(f"[AgentRegistry] compiled graph for {agent_slug}")
        return graph

    async def invalidate(self) -> None:
        self._cache.clear()
        self._loaded_at = 0.0
        self._compiled.clear()
        self._fallback_classes = self._discover_baseagent_subclasses()
        if self._redis:
            try:
                await self._redis.delete("agent_capabilities:v3")
            except Exception:
                pass
        logger.info("[AgentRegistry] cache invalidated")


async def create_agent_registry() -> AgentRegistry:
    from agentportcore.engine.config.settings import get_settings

    redis_client = None
    try:
        settings = get_settings()
        if settings.redis_url:
            import redis.asyncio as redis_async

            redis_client = redis_async.from_url(settings.redis_url)
            logger.info("[AgentRegistry] Redis client connected")
    except Exception as exc:
        logger.debug(f"[AgentRegistry] redis unavailable: {exc}")

    return AgentRegistry(redis_client=redis_client)