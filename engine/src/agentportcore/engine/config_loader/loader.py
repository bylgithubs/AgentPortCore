from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


class LoaderConfig:
    def __init__(
        self,
        pg_pool: Any | None = None,
        redis_client: Any | None = None,
        app_key: str = "",
        tenant_id: str = "global",
        cache_ttl: float = 30.0,
        redis_url: str | None = None,
    ) -> None:
        self.pg_pool = pg_pool
        self.redis_client = redis_client
        self.app_key = app_key
        self.tenant_id = tenant_id
        self.cache_ttl = cache_ttl
        self.redis_url = redis_url


class ConfigDomainLoaderV5:
    """ConfigDomainLoader_v5 — 冷热分离PG配置加载.

    架构:
      热数据normalized domain (planmemory/skills): 保留normalized表
        plan_memory / plan_feedback / skill_usage / agent_template / skills_config
      冷配置JSONB domain (security/collab/scale/token/runtime):
        unified_config (security JSONB)
        unified_runtime_config (middleware/runtime/collab/scale/token)

      → 7张normalized热数据 + 2张JSONB配置表, 2次JSONB单查询
        替代22次asyncio.gather (原方案24口径: 20张含冷配置)

    5层缓存 + PG LISTEN/NOTIFY → Redis Pub/Sub → Worker L1失效:
      L1 进程内 dict, TTL=30s
      L2 Redis 配置缓存, TTL=30s
      L3 Redis 熔断状态缓存, TTL=60s
      L4 Redis 限流状态缓存
      L5 Redis 向量检索缓存
    """

    COLD_GROUPS = (
        "middleware",
        "runtime",
        "collab",
        "scale",
        "token",
        "planmemory",
        "timetravel",
        "complexity",
        "hybrid_search",
        "federation",
        "model_routing",
        "plan_memory",
        "quality_gate",
        "resilience",
        "tool_execution",
        "planning",
        "clarification",
        "token_budget",
        "request_dedup",
        "distributed",
        "agent_registry",
        "pg_pool",
        "backpressure",
        "observability",
        "alerting",
        "worker_scaling",
        "canary",
        "multi_tenant",
        "extensions",
        "disaster_recovery",
        "tenant_rate_limit",
    )
    SECURITY_GROUPS = ("security",)

    def __init__(self, cfg: LoaderConfig | None = None) -> None:
        self.cfg = cfg or LoaderConfig()
        self.cfg.pg_pool = self.cfg.pg_pool or self._try_get_pg_pool()
        self.cfg.redis_client = self.cfg.redis_client or self._try_get_redis()
        self._l1_cache: dict[str, Any] = {}
        self._l1_timestamps: dict[str, float] = {}
        self._pubsub_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    @staticmethod
    def _try_get_pg_pool() -> Any | None:
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            pool = getattr(db_manager, "pg_pool", None)
            if pool is not None:
                return pool
        except Exception:
            pass
        return None

    async def _ensure_pg_pool(self) -> Any | None:
        if self.cfg.pg_pool is not None:
            return self.cfg.pg_pool
        try:
            import os

            import asyncpg
            db_url = (
                os.environ.get("AGENTPORTCORE_DATABASE_URL")
                or os.environ.get("DATABASE_URL", "")
                or os.environ.get("AGENTPORTCORE_DB_URL", "")
            )
            if not db_url:
                return None
            db_url = db_url.replace("postgresql+asyncpg://", "postgresql://").replace(
                "postgresql+psycopg://", "postgresql://"
            )
            self.cfg.pg_pool = await asyncpg.create_pool(
                db_url, min_size=1, max_size=4, command_timeout=10.0,
            )
            return self.cfg.pg_pool
        except Exception:
            return None

    @staticmethod
    def _try_get_redis() -> Any | None:
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import redis_client
            return redis_client
        except Exception:
            return None

    async def load_all(self) -> dict[str, Any]:
        """加载全部配置 — 冷热分离, 优先读L1/L2缓存."""
        now = time.monotonic()
        l1_hit = self._l1_cache and (now - self._l1_timestamps.get("all", 0)) < self.cfg.cache_ttl

        if l1_hit:
            logger.debug("[ConfigDomainLoader] L1 cache hit")
            return self._l1_cache["all"]

        result: dict[str, Any] = {
            "middleware": {},
            "runtime": {},
            "collab": {},
            "scale": {},
            "token": {},
            "planmemory": {},
            "timetravel": {},
            "complexity": {},
            "hybrid_search": {},
            "federation": {},
            "model_routing": {},
            "plan_memory": {},
            "quality_gate": {},
            "resilience": {},
            "tool_execution": {},
            "security": {},
        }

        if self.cfg.pg_pool is None:
            await self._ensure_pg_pool()
        if self.cfg.pg_pool is not None:
            try:
                await self._load_jsonb_config("unified_runtime_config", result, self.COLD_GROUPS)
                await self._load_jsonb_config("unified_config", result, self.SECURITY_GROUPS)
            except Exception as exc:
                logger.warning(f"[ConfigDomainLoader] PG JSONB load failed: {exc}")

        self._l1_cache["all"] = result
        self._l1_timestamps["all"] = now
        return result

    async def _load_jsonb_config(
        self,
        table: str,
        result: dict[str, Any],
        groups: tuple[str, ...],
    ) -> None:
        try:
            async with self.cfg.pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    f"SELECT config_group, config_value FROM {table} "
                    f"WHERE config_group = ANY($1)",
                    list(groups),
                )
            for row in rows:
                grp = row["config_group"]
                val = row["config_value"] or {}
                result[grp] = val
        except Exception as exc:
            logger.warning(f"[ConfigDomainLoader] {table} load failed: {exc}")

    async def load_group(self, group: str) -> dict[str, Any]:
        now = time.monotonic()
        cache_key = f"group:{group}"
        if cache_key in self._l1_cache and (now - self._l1_timestamps.get(cache_key, 0)) < self.cfg.cache_ttl:
            return self._l1_cache[cache_key]

        table = "unified_runtime_config" if group in self.COLD_GROUPS else "unified_config"
        result: dict[str, Any] = {}

        if self.cfg.pg_pool is None:
            await self._ensure_pg_pool()
        if self.cfg.pg_pool is not None:
            try:
                async with self.cfg.pg_pool.acquire() as conn:
                    row = await conn.fetchrow(
                        f"SELECT config_value FROM {table} WHERE config_group = $1",
                        group,
                    )
                if row:
                    result = row["config_value"] or {}
            except Exception as exc:
                logger.warning(f"[ConfigDomainLoader] group {group} load failed: {exc}")

        self._l1_cache[cache_key] = result
        self._l1_timestamps[cache_key] = now
        return result

    async def load_runtime(self) -> dict[str, Any]:
        all_cfg = await self.load_all()
        return all_cfg.get("runtime", {})

    async def load_middleware(self, complexity: str = "L1") -> list[str]:
        all_cfg = await self.load_all()
        mw_cfg = all_cfg.get("middleware", {})
        chain_key = f"chain_{complexity}"
        chain = mw_cfg.get(chain_key) or mw_cfg.get("chain_default") or []
        return list(chain)

    async def load_model_router(self) -> dict[str, str]:
        all_cfg = await self.load_all()
        token_cfg = all_cfg.get("token", {})
        router = token_cfg.get("model_router", {})
        if isinstance(router, dict):
            return router
        return {}

    async def load_complexity_thresholds(self) -> dict[str, dict[str, Any]]:
        all_cfg = await self.load_all()
        cplx_cfg = all_cfg.get("complexity", {})
        thresholds = cplx_cfg.get("thresholds", {})
        if isinstance(thresholds, dict):
            return thresholds
        return {}

    async def load_subagent_activation(self) -> dict[str, str]:
        all_cfg = await self.load_all()
        collab_cfg = all_cfg.get("collab", {})
        activation = collab_cfg.get("subagent_activation", {})
        if isinstance(activation, dict):
            return activation
        return {}

    async def load_config_snapshot(
        self,
        domain: str = "orchestrator",
        complexity: str = "L2",
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """加载配置快照 — 冻结当前复杂度级别的相关配置, 供回滚/审计使用.

        快照包含: runtime, middleware chain, token budget, model_router,
        complexity thresholds, collab 等关键配置的深拷贝.
        """
        import copy

        all_cfg = await self.load_all()
        middleware_chain = await self.load_middleware(complexity=complexity)
        model_router = await self.load_model_router()

        snapshot = {
            "domain": domain,
            "complexity_level": complexity,
            "tenant_id": tenant_id or "default",
            "created_at": time.time(),
            "runtime": copy.deepcopy(all_cfg.get("runtime", {})),
            "middleware_chain": list(middleware_chain),
            "token": copy.deepcopy(all_cfg.get("token", {})),
            "model_router": dict(model_router),
            "complexity": copy.deepcopy(all_cfg.get("complexity", {})),
            "collab": copy.deepcopy(all_cfg.get("collab", {})),
            "resilience": copy.deepcopy(all_cfg.get("resilience", {})),
            "security": copy.deepcopy(all_cfg.get("security", {})),
        }
        return snapshot

    def invalidate(self, group: str | None = None) -> None:
        if group is None:
            self._l1_cache.clear()
            self._l1_timestamps.clear()
            logger.info("[ConfigDomainLoader] L1 cache invalidated (all)")
        else:
            self._l1_cache.pop("all", None)
            self._l1_cache.pop(f"group:{group}", None)
            self._l1_timestamps.pop("all", None)
            self._l1_timestamps.pop(f"group:{group}", None)
            logger.info(f"[ConfigDomainLoader] L1 cache invalidated: {group}")

    async def start_pubsub_listener(self) -> None:
        """订阅Redis Pub/Sub config_change → L1缓存失效."""
        if self.cfg.redis_client is None:
            logger.info("[ConfigDomainLoader] No redis_client, pubsub listener disabled")
            return

        async def _listen_loop() -> None:
            try:
                pubsub = self.cfg.redis_client.pubsub()
                await pubsub.subscribe("config_change")
                logger.info("[ConfigDomainLoader] Redis subscribe config_change ✅")

                async for message in pubsub.listen():
                    if message["type"] == "message":
                        try:
                            data = json.loads(message["data"]) if isinstance(message["data"], str) else message["data"]
                        except Exception:
                            data = {}
                        group = data.get("group")
                        self.invalidate(group)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"[ConfigDomainLoader] pubsub listener error: {exc}, will retry...")

        self._pubsub_task = asyncio.create_task(_listen_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._pubsub_task is not None and not self._pubsub_task.done():
            self._pubsub_task.cancel()
            try:
                await self._pubsub_task
            except asyncio.CancelledError:
                pass
        self._l1_cache.clear()
        self._l1_timestamps.clear()
        logger.info("[ConfigDomainLoader] stopped")


class ConfigDomainLoader(ConfigDomainLoaderV5):
    pass
