from __future__ import annotations

import asyncio
import hashlib
import json
from abc import abstractmethod
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from langgraph.graph.state import CompiledStateGraph


MAX_SUBAGENT_DEPTH_DEFAULT = 1


class SubAgentDepthExceeded(Exception):
    """子智能体递归深度超过骨架声明的 max_subagent_depth."""

    def __init__(self, current_depth: int, max_depth: int, agent_slug: str) -> None:
        self.current_depth = current_depth
        self.max_depth = max_depth
        self.agent_slug = agent_slug
        super().__init__(
            f"SubAgent depth exceeded: current={current_depth}, "
            f"max={max_depth}, agent={agent_slug}"
        )


class GraphRegistryBackend:
    """集群共享 GraphRegistry 缓存后端 — 可替换为 Redis/PG 实现。

    默认是进程内 dict（单 worker），多 worker 部署时注入 Redis 或 PostgreSQL 后端，
    通过 invalidate_key/invalidate_agent 跨节点同步失效。

    注意: Graph 对象本身是 Python 实例（不可序列化跨进程），
    backend 只负责 **缓存键的失效通知**，graph 实例仍在各 worker 本地缓存。
    """

    async def invalidate_key(self, agent_id: str, context_hash: str) -> None: ...

    async def invalidate_agent(self, agent_id: str) -> None: ...

    async def invalidate_all(self) -> None: ...


class _InMemoryBackend(GraphRegistryBackend):
    async def invalidate_key(self, agent_id: str, context_hash: str) -> None: pass
    async def invalidate_agent(self, agent_id: str) -> None: pass
    async def invalidate_all(self) -> None: pass


class RedisGraphRegistryBackend(GraphRegistryBackend):
    """集群共享 GraphRegistry 缓存后端 — Redis Pub/Sub 模式.

    多 worker 部署时, 任意 worker 调用 invalidate_key / invalidate_agent /
    invalidate_all 都会通过 Redis Pub/Sub 广播到所有订阅的 worker, 各 worker
    收到后清除本地对应的 graph 缓存.

    Pub/Sub channel 约定:
      graph_registry:invalidate:key:{agent_id}:{context_hash}
      graph_registry:invalidate:agent:{agent_id}
      graph_registry:invalidate:all

    用法:
        redis_client = redis.asyncio.from_url("redis://localhost:6379")
        backend = RedisGraphRegistryBackend(redis_client)
        registry = GraphRegistry(backend=backend)
        await registry.start_subscription()  # 启动后台订阅
        # ... 使用 registry ...
        await registry.stop_subscription()
    """

    CHANNEL_KEY_FMT = "graph_registry:invalidate:key:{agent_id}:{hash}"
    CHANNEL_AGENT_FMT = "graph_registry:invalidate:agent:{agent_id}"
    CHANNEL_ALL = "graph_registry:invalidate:all"

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client
        self._pub: Any | None = None

    async def invalidate_key(self, agent_id: str, context_hash: str) -> None:
        ch = self.CHANNEL_KEY_FMT.format(agent_id=agent_id, hash=context_hash)
        await self._redis.publish(ch, b"1")

    async def invalidate_agent(self, agent_id: str) -> None:
        ch = self.CHANNEL_AGENT_FMT.format(agent_id=agent_id)
        await self._redis.publish(ch, b"1")

    async def invalidate_all(self) -> None:
        await self._redis.publish(self.CHANNEL_ALL, b"1")

    async def start_subscription(
        self,
        on_invalidate_key: Any,
        on_invalidate_agent: Any,
        on_invalidate_all: Any,
    ) -> asyncio.Task:
        """启动后台订阅任务, 收到其他 worker 的失效事件时回调对应函数."""

        async def _listener() -> None:
            pub = self._redis.pubsub()
            await pub.subscribe(
                self.CHANNEL_ALL,
                self.CHANNEL_AGENT_FMT.format(agent_id="+"),
                self.CHANNEL_KEY_FMT.format(agent_id="+", hash="+"),
            )
            self._pub = pub
            try:
                async for message in pub.listen():
                    ch = message.get("channel", "") or message.get("channel", b"")
                    if isinstance(ch, bytes):
                        ch = ch.decode()
                    if not ch or ch == "__init__":
                        continue
                    if ch == self.CHANNEL_ALL:
                        await on_invalidate_all()
                    elif ch.startswith("graph_registry:invalidate:agent:"):
                        aid = ch.split(":", 4)[-1]
                        await on_invalidate_agent(aid)
                    elif ch.startswith("graph_registry:invalidate:key:"):
                        parts = ch.split(":", 5)
                        aid = parts[4]
                        hsh = parts[5]
                        await on_invalidate_key(aid, hsh)
            finally:
                await pub.unsubscribe()
                await pub.close()

        return asyncio.create_task(_listener())


async def _compute_config_hash(context: dict) -> str:
    normalized = json.dumps(context, sort_keys=True, default=str)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


class GraphRegistry:
    """Graph 注册中心 — 按 (agent_id, config_hash) 缓存 CompiledStateGraph。

    backend 注入 GraphRegistryBackend 可实现多 worker 集群缓存失效同步。
    Graph 实例本身是本地 Python 对象，只在本地 worker 复用；backend 负责跨节点通知失效。
    """

    def __init__(self, backend: GraphRegistryBackend | None = None) -> None:
        self._cache: dict[tuple[str, str], CompiledStateGraph] = {}
        self._lock: asyncio.Lock = asyncio.Lock()
        self._hits: int = 0
        self._misses: int = 0
        self._backend = backend or _InMemoryBackend()

    @staticmethod
    def compute_key(agent_slug: str, context: dict[str, Any]) -> str:
        normalized = {
            "slug": agent_slug,
            "system_prompt": context.get("system_prompt", ""),
            "tools_count": len(context.get("tools", [])),
            "model": context.get("model", ""),
            "temperature": context.get("temperature"),
            "is_subagent": context.get("is_subagent", False),
            "subagent_depth": context.get("subagent_depth", 0),
            "skip_default_domain_tools": context.get("skip_default_domain_tools", False),
        }
        serialized = json.dumps(normalized, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    async def get_or_create(
        self,
        agent_id: str,
        context_hash: str,
        builder: Callable[[], Awaitable[CompiledStateGraph]],
    ) -> CompiledStateGraph:
        cache_key = (agent_id, context_hash)
        cached = self._cache.get(cache_key)
        if cached is not None:
            self._hits += 1
            return cached
        self._misses += 1

        async with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached
            graph = await builder()
            self._cache[cache_key] = graph
            return graph

    async def get_or_build(
        self,
        agent_slug: str,
        context: dict[str, Any],
        build_fn: Callable[[dict[str, Any]], Awaitable[CompiledStateGraph]],
    ) -> CompiledStateGraph:
        context_hash = self.compute_key(agent_slug, context)
        return await self.get_or_create(
            agent_id=agent_slug,
            context_hash=context_hash,
            builder=lambda: build_fn(context),
        )

    async def invalidate(
        self,
        agent_id: str | None = None,
        context_hash: str | None = None,
    ) -> None:
        if agent_id is None and context_hash is None:
            count = len(self._cache)
            self._cache.clear()
            await self._backend.invalidate_all()
            logger.info(f"GraphRegistry: cleared all {count} cached graphs (backend_invalidate_all)")
            return

        if context_hash is not None:
            self._cache.pop((agent_id or "*", context_hash), None)
            if agent_id:
                await self._backend.invalidate_key(agent_id, context_hash)
            logger.info(f"GraphRegistry: cleared graph agent={agent_id} hash={context_hash}")
            return

        self._cache = {k: v for k, v in self._cache.items() if k[0] != agent_id}
        await self._backend.invalidate_agent(agent_id)
        logger.info(f"GraphRegistry: cleared cached graphs for agent={agent_id} (backend_invalidate_agent)")

    def stats(self) -> dict:
        return {
            "total_cached": len(self._cache),
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 4),
            "backend": type(self._backend).__name__,
        }


graph_registry = GraphRegistry()


async def prepare_runtime_context(
    context: dict[str, Any],
    *,
    is_subagent: bool = False,
) -> dict[str, Any]:
    """运行时资源归一化入口 — 融合 AAP prepare_agent_runtime_context 模式.

    将散落在各 Agent _build_graph 内部的 prompt 模板加载、默认值填充、
    工具列表归一化统一收敛在此处. 所有 BaseAgent 子类的 _build_graph 应
    先调用此函数拿到归一化后的 context 再构建 graph.

    归一化内容:
    1. system_prompt — 若为空则从模板系统加载, 仍为空则落 DEFAULT
    2. model / temperature / max_tokens — 兜底默认值
    3. tools — 归一化为 list[str], 空列表留给子类决定默认注入哪些工具
    4. subagent 深度检查 — 若 context 带了 subagent_depth 则校验
    """
    ctx: dict[str, Any] = dict(context)

    if not ctx.get("system_prompt"):
        from agentportcore.engine.infrastructure.knowledge.prompt_templates import (
            ensure_default_templates,
            get_template_for_scene,
            render_template,
        )

        uid = ctx.get("uid") or "default-user"
        scene = ctx.get("prompt_scene", "subagent" if is_subagent else "chat")
        try:
            await ensure_default_templates(uid=uid)
            tpl = await get_template_for_scene(scene, uid=uid)
            if tpl:
                ctx["system_prompt"] = render_template(tpl)
        except Exception as exc:
            logger.debug(f"prepare_runtime_context prompt template lookup skipped: {exc}")

    if not ctx.get("system_prompt"):
        from agentportcore.engine.agents.chatbot.graph import DEFAULT_PROMPT

        ctx["system_prompt"] = DEFAULT_PROMPT

    ctx.setdefault("model", "deepseek-v4.1-flash")
    ctx.setdefault("temperature", 0.7)
    ctx.setdefault("max_tokens", 4096)
    ctx.setdefault("tools", [])
    ctx.setdefault("knowledges", [])
    ctx.setdefault("mcp_servers", [])
    ctx.setdefault("tool_approval_mode", "default")
    ctx.setdefault("disable_default_tools", False)
    ctx.setdefault("skip_default_domain_tools", False)
    ctx.setdefault("subagent_depth", 0)

    ctx["is_subagent"] = is_subagent

    return ctx


class BaseAgent:
    """Agent 骨架基类 — 融合 AAP BaseAgent + AgentPortCore AgentManifest 值对象.

    DDD 架构: 骨架(Subclass本身, 运行时不可变) → 实例(参数化灌料) → 运行(Run 记录).
    子类必须实现 _build_graph(context, 归一化后). 提供以下基类能力:

    核心钩子（子类可 override）:
    ┌──────────────────────────────────┬──────────────────────────────────────────────┐
    │ max_subagent_depth (类属性)      │ 骨架级子智能体深度上限, 默认 1.              │
    │                                  │ SubAgent 应声明 max_subagent_depth = 0.     │
    ├──────────────────────────────────┼──────────────────────────────────────────────┤
    │ build_middlewares(ctx, sub)      │ 集中构建 middleware 链.                      │
    │                                  │ 子类 override 时必须调用 super() 先拿默认链 │
    │                                  │ 再追加骨架专属中间件.                        │
    ├──────────────────────────────────┼──────────────────────────────────────────────┤
    │ get_default_tools(ctx, sub)      │ 骨架级默认工具注入钩子. 默认返回空列表.     │
    ├──────────────────────────────────┼──────────────────────────────────────────────┤
    │ _build_graph(ctx) [abstract]     │ 必须实现. ctx 已是 prepare_runtime_context  │
    │                                  │ 归一化后的 context, 不要再手动 setdefault.  │
    └──────────────────────────────────┴──────────────────────────────────────────────┘

    子类实现示例:
        class MyAgent(BaseAgent):
            max_subagent_depth = 2  # 允许 2 层递归

            async def build_middlewares(self, ctx, *, is_subagent=False):
                mws = await super().build_middlewares(ctx, is_subagent=is_subagent)
                if not is_subagent:
                    mws.append(MyCustomMiddleware())
                return mws

            async def _build_graph(self, ctx):
                # ctx 已是归一化后的 dict, 直接用
                model = llm_factory.create_llm(model=ctx["model"])
                return create_react_agent(model=model, tools=ctx["tools"])

    深度限制校验: get_graph() 自动调用 _check_subagent_depth(), 超过
    max_subagent_depth 会抛 SubAgentDepthExceeded. run_dag_node / SubagentExecutor
    已内置 +1 深度递增 + 异常捕获 → 403 forbidden 返回.
    """

    name: str = "base_agent"
    description: str = "base_agent"
    capabilities: list[str] = []
    max_subagent_depth: int = MAX_SUBAGENT_DEPTH_DEFAULT

    def __init__(self, **kwargs: Any) -> None:
        self._graph_cache: CompiledStateGraph | None = None

    @property
    def id(self) -> str:
        return self.__class__.__name__

    async def get_info(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "capabilities": self.capabilities,
            "max_subagent_depth": self.max_subagent_depth,
        }

    async def build_middlewares(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        """集中构建 middleware 链 — 子类可 override 以追加骨架专属中间件.

        AAP 模式: SubAgent 自动裁剪 middleware 链(无 steer、无 subagent、无 memory).
        AgentPortCore 默认:
          - ImageInput(必有) + OTel(可选)
          - SubAgent 额外挂 ToolFilterMiddleware(硬过滤黑名单工具)
        """
        middlewares: list[Any] = []

        try:
            from agentportcore.engine.agents.middlewares.image_input import (
                ImageInputCompatibilityMiddleware,
            )

            middlewares.append(ImageInputCompatibilityMiddleware())
        except Exception as exc:
            logger.debug(f"ImageInputMiddleware skipped: {exc}")

        if not is_subagent:
            try:
                from agentportcore.engine.agents.middlewares.otel_middleware import OTelModelMiddleware

                middlewares.append(OTelModelMiddleware())
            except Exception as exc:
                logger.debug(f"OTelMiddleware skipped: {exc}")
        else:
            try:
                from agentportcore.engine.agents.middlewares.core import ToolFilterMiddleware

                extra = set(context.get("disabled_tools", []))
                middlewares.append(ToolFilterMiddleware(extra_disabled=extra))
            except Exception as exc:
                logger.debug(f"ToolFilterMiddleware skipped: {exc}")

        return middlewares

    async def get_default_tools(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        """骨架级默认工具注入钩子 — 子类可 override."""
        return []

    def _check_subagent_depth(self, context: dict[str, Any]) -> None:
        current_depth = int(context.get("subagent_depth", 0))
        if current_depth > self.max_subagent_depth:
            raise SubAgentDepthExceeded(
                current_depth=current_depth,
                max_depth=self.max_subagent_depth,
                agent_slug=self.id,
            )

    @abstractmethod
    async def _build_graph(self, context: dict[str, Any]) -> CompiledStateGraph:
        pass

    async def get_graph(
        self,
        context: dict | None = None,
        **kwargs: Any,
    ) -> CompiledStateGraph:
        ctx = dict(context or {})
        ctx.setdefault("subagent_depth", 0)
        ctx.setdefault("is_subagent", False)

        self._check_subagent_depth(ctx)

        context_hash = await _compute_config_hash(ctx)
        return await graph_registry.get_or_create(
            agent_id=self.id,
            context_hash=context_hash,
            builder=lambda: self._build_graph(ctx),
        )

    async def reload_graph(self) -> None:
        self._graph_cache = None
        await graph_registry.invalidate(self.id)