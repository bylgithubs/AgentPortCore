from __future__ import annotations

import asyncio
import hashlib
import inspect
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
            "tools_count": len(context.get("tools") or []),
            "model": context.get("model", ""),
            "temperature": context.get("temperature"),
            "is_subagent": context.get("is_subagent", False),
            "subagent_depth": context.get("subagent_depth", 0),
            "skip_default_domain_tools": context.get("skip_default_domain_tools", False),
        }
        serialized = json.dumps(normalized, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    @property
    def stats(self) -> dict[str, Any]:
        total = self._hits + self._misses
        hit_rate = self._hits / total if total > 0 else 0.0
        return {
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(hit_rate, 4),
            "entries": len(self._cache),
        }

    def reset_stats(self) -> None:
        self._hits = 0
        self._misses = 0

    def reset(self) -> None:
        """Clear all cached graphs and recreate the asyncio lock.

        Cached CompiledStateGraph instances may hold event-loop-bound resources
        (e.g. httpx async clients inside LLM nodes). When the event loop changes
        (e.g. between async tests), reusing them raises "Event loop is closed".
        The asyncio.Lock likewise binds to the first loop that acquires it, so it
        must be recreated as well.
        """
        self._cache.clear()
        self._lock = asyncio.Lock()
        self._hits = 0
        self._misses = 0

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
            logger.debug(f"[GraphRegistry] HIT agent={agent_id} hash={context_hash}")
            return cached
        self._misses += 1
        logger.debug(f"[GraphRegistry] MISS agent={agent_id} hash={context_hash} — building...")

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




graph_registry = GraphRegistry()


_pg_prompt_cache: dict[str, Any] = {}
_pg_acl_cache: dict[str, Any] = {}


async def _load_prompt_from_pg(agent_slug: str) -> str | None:
    """从 agent_prompts_v20 表加载指定 agent 的 system_prompt.

    30s TTL 内存缓存; PG 不可用时返回 None (fallback 模板/DEFAULT).
    """
    import time

    cached = _pg_prompt_cache.get(agent_slug)
    if cached and (time.monotonic() - cached["loaded_at"]) < 30:
        return cached["prompt"]

    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    if not s.database_url:
        return None

    psycopg_url = s.database_url.replace("postgresql+asyncpg://", "postgresql://")
    psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")

    try:
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(psycopg_url) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT system_prompt FROM agentportcore.agent_prompts_v20 "
                    "WHERE agent_slug = %s AND swarm_enabled = TRUE",
                    (agent_slug,),
                )
                row = await cur.fetchone()
    except Exception as exc:
        logger.debug(f"[_load_prompt_from_pg] failed: {exc}")
        return None

    prompt = row[0] if row else None
    _pg_prompt_cache[agent_slug] = {"prompt": prompt, "loaded_at": time.monotonic()}
    return prompt


async def _load_tool_acl_from_pg(agent_slug: str) -> dict[str, list[str]]:
    """从 tool_acl_v20 表加载指定 agent 的 block_tools / allow_tools.

    30s TTL 内存缓存; PG 不可用时返回空 {}.
    """
    import time

    cached = _pg_acl_cache.get(agent_slug)
    if cached and (time.monotonic() - cached["loaded_at"]) < 30:
        return cached["acl"]

    from agentportcore.engine.config.settings import get_settings

    s = get_settings()
    if not s.database_url:
        return {}

    psycopg_url = s.database_url.replace("postgresql+asyncpg://", "postgresql://")
    psycopg_url = psycopg_url.replace("postgresql+psycopg://", "postgresql://")

    try:
        from psycopg import AsyncConnection

        async with await AsyncConnection.connect(psycopg_url) as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT block_tools, allow_tools FROM agentportcore.tool_acl_v20 "
                    "WHERE agent_slug = %s",
                    (agent_slug,),
                )
                row = await cur.fetchone()
    except Exception as exc:
        logger.debug(f"[_load_tool_acl_from_pg] failed: {exc}")
        return {}

    acl = {}
    if row:
        acl = {
            "block_tools": row[0] or [],
            "allow_tools": row[1] or [],
        }
    _pg_acl_cache[agent_slug] = {"acl": acl, "loaded_at": time.monotonic()}
    return acl


def _current_datetime_note() -> str:
    """生成注入到 system_prompt 的「当前时间」备注。

    模型不掌握真实当前时间, 若不注入会凭训练记忆猜测 (常偏差一天),
    或调用沙箱 `date` 取到容器 UTC 时间 (凌晨时段比本地慢一天)。
    在此统一注入 app 时区的当前时间, 作为模型回答日期/时间类问题的权威依据。
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from agentportcore.engine.config.settings import get_settings

    tz_name = (get_settings().app_timezone or "").strip() or "Asia/Shanghai"
    try:
        now = datetime.now(ZoneInfo(tz_name))
    except ZoneInfoNotFoundError:
        now = datetime.now().astimezone()
        tz_name = now.tzname() or tz_name
    weekday_cn = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"][
        now.weekday()
    ]
    tz_label = "北京时间" if tz_name in ("Asia/Shanghai", "Asia/Chongqing", "PRC") else tz_name
    return (
        f"\n\n[当前时间] 现在是 {now.year}年{now.month}月{now.day}日 {weekday_cn} "
        f"{now.hour:02d}:{now.minute:02d}（{tz_label}，{tz_name}）。"
        f"回答涉及日期、时间、星期、节假日的问题时, 必须且只能使用此时间, 严格遵守以下铁律: "
        f"1) 只输出本地时区({tz_label})的日期/时间, 严禁输出或提及 UTC、GMT、Zulu 或任何其他时区; "
        f"2) 严禁做时区换算, 严禁同时罗列多个时区或两套时间; "
        f"3) 即使调用沙箱 date、web_search 或其他工具返回不同时间(含 UTC), 也一律以本条为准, 不得采信、不得展示、不得在说明/补充/来源中提及; "
        f"4) 不得凭训练记忆或猜测日期; "
        f"5) 对「今天几号」「今天星期几」「现在几点」等直接提问, 直接给出唯一答案即可, 不要附加任何时区说明、换算解释或冗余补充。"
    )


async def prepare_runtime_context(
    context: dict[str, Any] | Any,
    *,
    is_subagent: bool = False,
    agent_slug: str | None = None,
) -> dict[str, Any]:
    """运行时资源归一化入口 — 融合运行时上下文归一化模式 + 强类型 Context.

    接受 dict 或 BaseContext 实例:
      - dict: 直接使用, 按 hardcoded 默认值兜底
      - BaseContext: 转 to_runtime_dict() 后, 再用 configurable 默认值补齐

    归一化内容:
    1. system_prompt — 优先 context 值, 然后 PG agent_prompts_v20, 然后模板系统, 最后 DEFAULT
    2. model / temperature / max_tokens — 兜底默认值
    3. tools / knowledges / subagents — 归一化为 list
    4. is_subagent / subagent_depth — 注入运行时标记
    5. runtime_only 字段(uid/run_id/thread_id/subagent_depth 等)不被 configurable override 覆盖
    """
    if hasattr(context, "to_runtime_dict"):
        ctx: dict[str, Any] = context.to_runtime_dict()
    else:
        ctx = dict(context or {})

    if not ctx.get("system_prompt") and agent_slug:
        _pg_prompt = await _load_prompt_from_pg(agent_slug)
        if _pg_prompt:
            ctx["system_prompt"] = _pg_prompt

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

    from agentportcore.engine.config.settings import get_settings as _gs
    _s = _gs()

    ctx.setdefault("model", _s.default_llm_model)
    ctx.setdefault("temperature", _s.default_llm_temperature)
    ctx.setdefault("max_tokens", _s.default_llm_max_tokens)
    ctx.setdefault("tools", [])
    ctx.setdefault("knowledges", [])
    ctx.setdefault("mcp_servers", [])
    ctx.setdefault("subagents", [])
    ctx.setdefault("tool_approval_mode", "default")
    ctx.setdefault("disable_default_tools", False)
    ctx.setdefault("skip_default_domain_tools", False)
    ctx.setdefault("disabled_tools", [])

    if agent_slug:
        _acl = await _load_tool_acl_from_pg(agent_slug)
        if _acl.get("block_tools"):
            existing = set(ctx.get("disabled_tools") or [])
            existing.update(_acl["block_tools"])
            ctx["disabled_tools"] = sorted(existing)
        if _acl.get("allow_tools"):
            ctx["allow_tools"] = _acl["allow_tools"]

    ctx.setdefault("query_intent", "default")
    ctx.setdefault("query_scene_hint", "")
    ctx.setdefault("subagent_depth", 0)
    ctx.setdefault("sandbox_workdir", None)

    if ctx.get("query_scene_hint") and ctx["query_scene_hint"] not in ctx["system_prompt"]:
        ctx["system_prompt"] = ctx["system_prompt"] + "\n\n" + ctx["query_scene_hint"]

    if ctx.get("kb_ids"):
        _kb_ids = ctx["kb_ids"] if isinstance(ctx["kb_ids"], list) else [str(ctx["kb_ids"])]
        _kb_hint = f"\n\n[系统提示] 用户本次对话指定了以下知识库: {', '.join(str(x) for x in _kb_ids)}。当你使用 kb_search 工具时，请优先使用这些知识库。"
        if _kb_hint not in ctx["system_prompt"]:
            ctx["system_prompt"] = ctx["system_prompt"] + _kb_hint

    ctx["is_subagent"] = is_subagent

    if is_subagent:
        ctx["temperature"] = min(float(ctx["temperature"]), 0.3)
        ctx["max_tokens"] = min(int(ctx["max_tokens"]), 4096)
        if not ctx.get("prompt_scene"):
            ctx["prompt_scene"] = "subagent"
        if not ctx.get("skip_default_domain_tools"):
            ctx["skip_default_domain_tools"] = True
        if not ctx.get("disable_default_tools"):
            ctx["disable_default_tools"] = True

    _sp = ctx.get("system_prompt") or ""
    if "[当前时间]" not in _sp:
        ctx["system_prompt"] = _sp + _current_datetime_note()

    return ctx


class BaseAgent:
    """Agent 骨架基类 — 融合 BaseAgent 骨架 + AgentManifest 值对象.

    DDD 架构: 骨架(Subclass本身, 运行时不可变) → 实例(参数化灌料) → 运行(Run 记录).
    子类必须实现 _build_graph(context, 归一化后). 提供以下基类能力:

    核心钩子（子类可 override）:
    ┌──────────────────────────────────┬──────────────────────────────────────────────┐
    │ context_schema_slug (类属性)     │ 显式声明 Context Schema, AgentRegistry 会   │
    │                                  │ 同步到 Manifest.context_schema_slug.        │
    │                                  │ 不传则从 class 名反推 Context 子类.         │
    ├──────────────────────────────────┼──────────────────────────────────────────────┤
    │ default_config (类属性)          │ 骨架级默认配置 — 实例层没 override 时自动   │
    │                                  │ 生效. 改骨架 default_config 后所有未显式    │
    │                                  │ override 的实例自动受益.                     │
    ├──────────────────────────────────┼──────────────────────────────────────────────┤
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
    │                                  │ 归一化后的 dict, 不要再手动 setdefault.  │
    └──────────────────────────────────┴──────────────────────────────────────────────┘

    子类实现示例:
        class MyAgent(BaseAgent):
            context_schema_slug = "ChatbotContext"
            default_config = {"temperature": 0.5, "subagents": ["researcher"]}
            max_subagent_depth = 2  # 允许 2 层递归

            async def build_middlewares(self, ctx, *, is_subagent=False):
                mws = await super().build_middlewares(ctx, is_subagent=is_subagent)
                if not is_subagent:
                    mws.append(MyCustomMiddleware())
                return mws

            async def _build_graph(self, ctx):
                model = llm_factory.create_llm(model=ctx["model"])
                return create_react_agent(model=model, tools=ctx["tools"])

    深度限制校验: get_graph() 自动调用 _check_subagent_depth(), 超过
    max_subagent_depth 会抛 SubAgentDepthExceeded. run_dag_node / SubagentExecutor
    已内置 +1 深度递增 + 异常捕获 → 403 forbidden 返回.
    """

    name: str = "base_agent"
    description: str = "base_agent"
    capabilities: list[str] = []
    context_schema_slug: str | None = None
    default_config: dict[str, Any] = {}
    max_subagent_depth: int = MAX_SUBAGENT_DEPTH_DEFAULT
    supported_plan_levels: tuple[str, ...] = ("direct",)
    can_orchestrate: bool = False
    exposes_as_tool: bool = False
    enable_checkpoint: bool = True

    def __init__(self, **kwargs: Any) -> None:
        self._graph_cache: CompiledStateGraph | None = None

    def _get_checkpointer(self) -> Any | None:
        if not self.enable_checkpoint:
            return None
        try:
            from langgraph.checkpoint.memory import MemorySaver
            return MemorySaver()
        except Exception:
            return None

    @property
    def id(self) -> str:
        return self.__class__.__name__

    async def get_info(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "capabilities": self.capabilities,
            "context_schema_slug": self.context_schema_slug,
            "default_config": self.default_config,
            "max_subagent_depth": self.max_subagent_depth,
            "supported_plan_levels": self.supported_plan_levels,
            "can_orchestrate": self.can_orchestrate,
            "is_subagent_capable": self.is_subagent_capable,
            "exposes_as_tool": self.exposes_as_tool,
        }

    def as_tool(self, *, context: dict[str, Any] | None = None) -> Any:
        """将骨架封装为 LangChain tool, 供 primary 骨架的 LangGraph 调用.

        返回一个 StructuredTool (content_and_artifact 模式), 内部通过 SubagentExecutor
        委派执行目标骨架的 LangGraph.

        需要 exposes_as_tool=True + is_subagent_capable=True.
        """
        if not self.exposes_as_tool:
            logger.warning(
                f"as_tool() called on non-tool-exposing skeleton: {self.id} (set exposes_as_tool=True)"
            )
            return None
        if not self.is_subagent_capable:
            logger.warning(
                f"as_tool() called on non-subagent-capable skeleton: {self.id}"
            )

        from langchain_core.tools import StructuredTool
        import functools

        from agentportcore.engine.domain.entities.tool_result import ToolResult, fail, ok

        _skel_id = self.id
        _skel_name = self.name
        _skel_desc = self.description
        _ctx = context or {}

        async def invoke_subagent(task: str):
            try:
                from agentportcore.engine.domain.dynamic.services.subagent_executor import execute_subagent_task

                result = await execute_subagent_task(
                    agent_slug=_skel_id,
                    task=task,
                    context=_ctx,
                )
                if isinstance(result, str):
                    return ok(text=result, metadata={"subagent": _skel_id})
                if isinstance(result, ToolResult):
                    return result
                from agentportcore.engine.domain.entities.task_result import task_result_to_text
                return ok(data={"result": result}, text=task_result_to_text(result), metadata={"subagent": _skel_id})
            except Exception as exc:
                logger.error(f"as_tool subagent invoke failed [{_skel_id}]: {exc}")
                return fail(error=str(exc), text=f"[subagent {_skel_id} error] {exc}")

        @functools.wraps(invoke_subagent)
        async def _wrapped(*args, **kwargs):
            result = await invoke_subagent(*args, **kwargs)
            return result.to_llm_text(), result

        return StructuredTool.from_function(
            coroutine=_wrapped,
            name=f"invoke_{self.id.lower()}",
            description=(
                f"调用子智能体 {self.name} — {self.description}. "
                f"适用于: {', '.join(self.capabilities[:3])}."
            ),
            response_format="content_and_artifact",
        )

    def handoff_to(self, target_agent_id: str, *, description: str | None = None) -> Any:
        """为 LangGraph 骨架创建 handoff tool, 实现 node-to-node 任务转交.

        使用 langgraph_swarm.create_handoff_tool 官方实现:
          返回 Command(goto=target, graph=Command.PARENT, update={messages, active_agent})
          → LangGraph subgraph 内调用时自动停止 subgraph、路由 parent graph 的 target node.

        区别于 as_tool()：handoff 在骨架 LangGraph 内部流转上下文和对话历史,
        as_tool() 是 primary 骨架委派执行 subagent 骨架的 LangGraph.

        Args:
            target_agent_id: 目标骨架 id / swarm node 名 (需在 agent_registry 中注册)
            description: handoff 触发条件描述 (给 LLM 看的 doc)

        Returns:
            LangChain BaseTool, 可直接加入 LangGraph 的 tools 列表
        """
        from langgraph_swarm import create_handoff_tool

        _desc = description or f"当当前 Agent 无法处理请求时, handoff 到 {target_agent_id}"
        tool = create_handoff_tool(
            agent_name=target_agent_id,
            name=f"handoff_to_{target_agent_id}",
            description=_desc,
        )
        logger.debug(f"[handoff_tool] {self.id} → {target_agent_id} (langgraph_swarm Command.PARENT)")
        return tool

    def build_handoff_tools(
        self,
        targets: list[str] | None = None,
    ) -> list[Any]:
        """批量构建 handoff tools. 默认 target 为 agent_registry 中所有 is_subagent_capable 骨架.

        Args:
            targets: 指定目标骨架 id 列表, None 则自动从 registry 收集

        Returns:
            handoff tool 列表
        """
        if targets is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry

                targets = [
                    a["id"]
                    for a in agent_registry.get_all()
                    if a.get("is_subagent_capable")
                    and a["id"] != self.id
                ]
            except Exception:
                targets = []

        return [self.handoff_to(t) for t in targets]

    async def build_middlewares(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        """集中构建 middleware 链 — 子类可 override 以追加骨架专属中间件.

        SubAgent 模式: 自动裁剪 middleware 链(无 steer、无 subagent、无 memory).
        AgentPortCore 默认:
          - MetricsMiddleware (Token 用量 + 耗时统计)
          - ContextWindowMiddleware (上下文裁剪 + LLM 摘要)
          - GovernanceMiddleware (Prompt 注入检测 + HITL 治理)
          - ImageInput(必有)
          - OTel(主Agent可选)
          - ToolFilterMiddleware(SubAgent 硬过滤黑名单工具)
        """
        middlewares: list[Any] = []

        try:
            from agentportcore.engine.agents.middlewares.core import MetricsMiddleware
            middlewares.append(MetricsMiddleware())
        except Exception as exc:
            logger.debug(f"MetricsMiddleware skipped: {exc}")

        try:
            from agentportcore.engine.agents.middlewares.core import ContextWindowMiddleware
            middlewares.append(ContextWindowMiddleware())
        except Exception as exc:
            logger.debug(f"ContextWindowMiddleware skipped: {exc}")

        try:
            from agentportcore.engine.agents.middlewares.core import GovernanceMiddleware
            disabled = context.get("disabled_tools") or []
            middlewares.append(GovernanceMiddleware(disabled_tools=list(disabled)))
        except Exception as exc:
            logger.debug(f"GovernanceMiddleware skipped: {exc}")

        try:
            from agentportcore.engine.agents.middlewares.image_input import (
                ImageInputCompatibilityMiddleware,
            )

            middlewares.append(ImageInputCompatibilityMiddleware())
        except Exception as exc:
            logger.debug(f"ImageInputMiddleware skipped: {exc}")

        if not is_subagent:
            try:
                from agentportcore.engine.agents.middlewares.otel_middleware import (
                    OTelModelMiddleware,
                    OTelToolMiddleware,
                )

                middlewares.append(OTelModelMiddleware())
                middlewares.append(OTelToolMiddleware())
            except Exception as exc:
                logger.debug(f"OTelMiddleware skipped: {exc}")

            try:
                from agentportcore.engine.agents.middlewares.core import LoopDetectorMiddleware

                middlewares.append(LoopDetectorMiddleware())
            except Exception as exc:
                logger.debug(f"LoopDetectorMiddleware skipped: {exc}")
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
        """获取或构建编译后的 LangGraph, 按 (agent_id, config_hash) 缓存.

        context 可以是:
          - dict: 直接使用
          - BaseContext 实例: 自动转 to_runtime_dict()
          - None: 使用空 dict
        """
        if not getattr(self, "_base_mws_checked", False):
            self._base_mws_checked = True
            base_file = inspect.getsourcefile(BaseAgent.build_middlewares)
            sub_file = inspect.getsourcefile(type(self).build_middlewares)
            if sub_file and sub_file != base_file:
                logger.debug(
                    f"[{self.id}] build_middlewares is overridden by subclass — "
                    "make sure to call `await super().build_middlewares(ctx, is_subagent=...)` "
                    "to include default middleware chain."
                )

        ctx: dict[str, Any] = {}
        if context is None:
            ctx = {}
        elif hasattr(context, "to_runtime_dict"):
            ctx = context.to_runtime_dict()
        elif isinstance(context, dict):
            ctx = dict(context)
        else:
            ctx = dict(context or {})

        ctx.setdefault("subagent_depth", 0)
        ctx.setdefault("is_subagent", False)

        self._check_subagent_depth(ctx)

        resolved = await prepare_runtime_context(ctx, agent_slug=self.id)
        ctx["system_prompt"] = resolved.get("system_prompt", ctx.get("system_prompt", ""))

        if ctx.get("swarm_mode") and ctx.get("handoff_targets"):
            targets = ctx["handoff_targets"]
            existing_tools = ctx.setdefault("tools", [])
            existing_names = {getattr(t, "name", None) for t in existing_tools}
            _local_count = 0
            _remote_count = 0
            _local_slugs: set[str] = set()
            try:
                from agentportcore.engine.agents.swarm_v20.swarm import ALL_AGENT_SLUGS

                _local_slugs = set(ALL_AGENT_SLUGS)
            except Exception:
                pass
            for target in targets:
                handoff_name = f"handoff_to_{target}"
                if handoff_name not in existing_names:
                    _tool = None
                    _is_local = target in _local_slugs
                    if _is_local:
                        try:
                            _tool = self.handoff_to(target)
                            _local_count += 1
                        except Exception as _local_err:
                            logger.warning(
                                f"[swarm_handoff] local handoff_to_{target} failed: {_local_err}"
                            )
                            _is_local = False
                    if not _is_local:
                        try:
                            from agentportcore.engine.agents.swarm_v20.remote_handoff import (
                                build_remote_handoff_tool,
                            )
                            _tool = build_remote_handoff_tool(target)
                            if _tool is not None:
                                _remote_count += 1
                                logger.info(
                                    f"[swarm_handoff] {target} not local → Federation remote handoff"
                                )
                        except Exception as _fed_err:
                            logger.warning(
                                f"[swarm_handoff] remote handoff_to_{target} failed: {_fed_err}"
                            )
                    if _tool is not None:
                        existing_tools.append(_tool)
            logger.debug(
                f"[swarm_handoff] injected {_local_count + _remote_count} handoff tools "
                f"(local={_local_count}, remote={_remote_count}) → {self.id}"
            )

        context_hash = await _compute_config_hash(ctx)
        return await graph_registry.get_or_create(
            agent_id=self.id,
            context_hash=context_hash,
            builder=lambda: self._build_graph(ctx),
        )

    async def reload_graph(self) -> None:
        self._graph_cache = None
        await graph_registry.invalidate(self.id)