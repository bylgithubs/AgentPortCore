from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import time
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.prebuilt import ToolNode
from langgraph.types import Send
from loguru import logger

from agentportcore.engine.domain.entities.task_result import TaskResult, task_error, task_ok, task_result_to_text, task_skipped

logger = logging.getLogger(__name__)


_PERMANENT_ERROR_INDICATORS: tuple[str, ...] = (
    "permission denied",
    "unauthorized",
    "forbidden",
    "not found",
    "no such",
    "invalid argument",
    "schema",
    "validation",
    "syntax",
)


def _is_permanent_error(exc: BaseException) -> bool:
    """判断是否为永久错误 (不重试)."""
    msg = str(exc).lower()
    return any(ind in msg for ind in _PERMANENT_ERROR_INDICATORS)


_DEFAULT_PII_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b1[3-9]\d{9}\b"), "[PHONE]"),
    (re.compile(r"\b\d{17}[\dXx]\b"), "[ID_CARD]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[EMAIL]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[IP]"),
    (re.compile(r"(?i)sk-[A-Za-z0-9]{16,}"), "[API_KEY]"),
    (re.compile(r"(?i)(password|passwd|pwd|secret|token)['\"\\s:=]+['\"][^'\"]{3,}['\"]"), "\\1[REDACTED]"),
]

_DEFAULT_PII_REPLACEMENTS: dict[str, str] = {
    "phone": "[PHONE]",
    "id_card": "[ID_CARD]",
    "email": "[EMAIL]",
    "ip": "[IP]",
    "api_key": "[API_KEY]",
    "bank_card": "[BANK_CARD]",
    "password": "[REDACTED]",
}


def _load_pii_patterns() -> list[tuple[re.Pattern, str]]:
    """从 PG unified_runtime_config.security.pii_patterns 加载 PII 模式, 失败回退默认值."""
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_value->'pii_patterns' FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'security'"
                )
                row = cur.fetchone()
                if row and isinstance(row[0], dict) and row[0]:
                    patterns: list[tuple[re.Pattern, str]] = []
                    for name, regex in row[0].items():
                        if not isinstance(regex, str) or not regex:
                            continue
                        replacement = _DEFAULT_PII_REPLACEMENTS.get(name, f"[{name.upper()}]")
                        try:
                            patterns.append((re.compile(regex, re.IGNORECASE), replacement))
                        except re.error:
                            continue
                    if patterns:
                        return patterns
        finally:
            conn.close()
    except Exception:
        pass
    return list(_DEFAULT_PII_PATTERNS)


def _load_tool_execution_config() -> dict[str, Any]:
    """从 PG unified_runtime_config.tool_execution 加载配置, 失败回退默认值."""
    cfg: dict[str, Any] = {
        "max_concurrent": 10,
        "result_cache_enabled": True,
        "result_max_chars": 8000,
        "large_result_threshold_bytes": 1048576,
        "rate_limit": {"enabled": True, "default_qps": 10},
        "circuit_breaker": {"failure_threshold": 5, "cool_down_seconds": 60},
        "retry": {
            "max_attempts": 3,
            "base_delay_seconds": 1,
            "max_delay_seconds": 30,
            "jitter": True,
        },
        "hard_timeout_seconds": 120,
        "pii_sanitization": True,
    }
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'tool_execution'"
                )
                row = cur.fetchone()
                if row and row[0]:
                    for key, value in row[0].items():
                        cfg[key] = value
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


def _load_resilience_failure_prediction_config() -> dict[str, Any]:
    """从 PG unified_runtime_config.resilience.failure_prediction 加载配置."""
    cfg: dict[str, Any] = {}
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_value->'failure_prediction' FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'resilience'"
                )
                row = cur.fetchone()
                if row and isinstance(row[0], dict):
                    cfg = row[0]
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


class ExecutionService:
    """ExecutionService — Send 分发 + ToolNode 执行统一入口 (实施方案4/7).

    职责:
      - build_sends: 规划 → Send 列表 (依赖拓扑 + 并行批次)
      - execute_task: 单任务执行 + 生产级增强 (缓存/限流/熔断/幂等/PII/大结果摘要)
      - sanitize_pii / summarize_large_result: 辅助工具

    复用:
      - AgentFactory.create (config_loader)
      - circuit_breaker_check/record (infrastructure.cache.redis_cache)
      - cache_get/set (infrastructure.cache.redis_cache)
    """

    RESULT_MAX_CHARS = 8000
    CACHE_TTL = 3600.0
    IDEMPOTENCY_TTL = 86400.0
    HEARTBEAT_TTL = 60
    MAX_STEPS_PER_SEGMENT = 8
    DEFAULT_HARD_TIMEOUT_SECONDS = 120

    def __init__(
        self,
        agent_factory: Any | None = None,
        tools: list[Any] | None = None,
        result_max_chars: int | None = None,
        retry_config: dict[str, Any] | None = None,
        hard_timeout_seconds: float | None = None,
        failure_prediction_config: dict[str, Any] | None = None,
        rate_limit_config: dict[str, Any] | None = None,
    ) -> None:
        self._agent_factory = agent_factory
        self._tools: list[Any] = tools or []
        self._tool_node: ToolNode | None = None
        self._init_tool_node()
        self._result_max_chars = result_max_chars if result_max_chars is not None else self.RESULT_MAX_CHARS
        self._retry_config = retry_config or {
            "max_attempts": 3,
            "base_delay_seconds": 1,
            "max_delay_seconds": 30,
            "jitter": True,
        }
        self._hard_timeout_seconds = (
            hard_timeout_seconds
            if hard_timeout_seconds is not None
            else self.DEFAULT_HARD_TIMEOUT_SECONDS
        )
        self._failure_prediction_config = failure_prediction_config or {}
        self._rate_limit_config = rate_limit_config or {"enabled": True, "default_qps": 10}
        self._local_rate_buckets: dict[str, tuple[float, int]] = {}

    @classmethod
    def from_config(cls, agent_factory: Any | None = None) -> ExecutionService:
        """从 PG unified_runtime_config.tool_execution 加载配置创建实例.

        配置加载失败时回退到默认值.
        """
        cfg = _load_tool_execution_config()
        fp_cfg = _load_resilience_failure_prediction_config()
        return cls(
            agent_factory=agent_factory,
            result_max_chars=cfg.get("result_max_chars", cls.RESULT_MAX_CHARS),
            retry_config=cfg.get("retry"),
            hard_timeout_seconds=cfg.get("hard_timeout_seconds", cls.DEFAULT_HARD_TIMEOUT_SECONDS),
            failure_prediction_config=fp_cfg,
            rate_limit_config=cfg.get("rate_limit"),
        )

    async def _get_agent_factory(self) -> Any:
        if self._agent_factory is not None:
            return self._agent_factory
        from agentportcore.engine.config_loader import AgentFactory
        return AgentFactory()

    def _init_tool_node(self) -> None:
        """初始化 LangGraph ToolNode 统一工具执行入口.

        优先使用传入的 tools, 否则从全局 tool_registry 加载.
        所有工具经 wrap_tools 增强 (幂等缓存/限流/PII脱敏/大结果摘要) 后注册到 ToolNode.
        """
        try:
            tools = self._tools
            if not tools:
                from agentportcore.engine.interfaces.tool_registry import tool_registry
                tools = [t.callable for t in tool_registry.list_all() if t.callable is not None]
            if not tools:
                self._tool_node = None
                return
            wrapped = ExecutionService.wrap_tools(tools)
            self._tool_node = ToolNode(wrapped)
            logger.info(f"[ExecutionService] ToolNode initialized with {len(wrapped)} enhanced tools")
        except Exception as exc:
            logger.warning(f"[ExecutionService] ToolNode init failed, fallback to agent-internal execution: {exc}")
            self._tool_node = None

    def get_tool_node(self) -> ToolNode | None:
        """返回 ToolNode 实例 (供 agent 构建时复用统一增强工具集)."""
        return self._tool_node

    def get_enhanced_tools(self) -> list[Any]:
        """返回经 wrap_tools 增强后的工具列表 (供 AgentFactory 注入 agent)."""
        if self._tool_node is not None:
            return list(getattr(self._tool_node, "tools_by_name", {}).values()) or self._tools
        return ExecutionService.wrap_tools(self._tools) if self._tools else []

    async def execute_tool(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        *,
        retry_on_error: bool = True,
    ) -> Any:
        """通过 ToolNode 统一执行单个工具调用.

        适用于 Planner 直接指定 tool+args 的工具级任务.
        对于需要 agent 自主推理的复杂任务, 仍走 execute_task (agent_graph.ainvoke).
        """
        if self._tool_node is None:
            raise RuntimeError("ToolNode not initialized; no tools registered")
        tool_call = {
            "name": tool_name,
            "args": tool_args,
            "id": f"call_{hashlib.md5(json.dumps({'name': tool_name, 'args': tool_args}, default=str).encode()).hexdigest()[:8]}",
            "type": "tool_call",
        }
        from langchain_core.messages import AIMessage
        from langchain_core.runnables import RunnableConfig
        from langgraph.runtime import Runtime
        msg = AIMessage(content="", tool_calls=[tool_call])
        config: RunnableConfig = {"configurable": {"thread_id": f"tool_{tool_call['id']}"}}
        result = await self._tool_node.ainvoke([msg], config=config, runtime=Runtime())
        if isinstance(result, list) and result:
            first = result[0]
            if isinstance(first, ToolMessage):
                return first.content
            return first
        return result

    @staticmethod
    def get_ready_tasks(
        plan: dict[str, Any],
        executed_tasks: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """获取依赖就绪的任务列表.

        一个任务就绪当且仅当其所有依赖 (depends_on/requires) 都在 executed_tasks 中.

        Args:
            plan: {"tasks": [...]} 格式
            executed_tasks: 已完成的 task_id 集合

        Returns:
            就绪任务 dict 列表
        """
        if isinstance(plan, list):
            tasks = plan
        elif isinstance(plan, dict):
            tasks = plan.get("tasks", [])
        else:
            return []

        if not tasks:
            return []

        executed = executed_tasks or set()
        ready: list[dict[str, Any]] = []
        for task in tasks:
            task_dict = task.model_dump() if hasattr(task, "model_dump") else dict(task)
            task_id = task_dict.get("task_id", "")
            if task_id and task_id in executed:
                continue
            deps = task_dict.get("depends_on")
            if deps is None:
                deps = task_dict.get("requires")
            deps = list(deps or [])
            if all(d in executed for d in deps):
                ready.append(task_dict)
        return ready

    @staticmethod
    def build_sends(
        plan: dict[str, Any],
        node_name: str = "_execute_single_task",
        skip_tasks: set[str] | None = None,
        executed_tasks: set[str] | None = None,
    ) -> list[Send]:
        """规划 → Send 列表 (仅派发依赖就绪的任务).

        支持两种输入格式:
          1. {"tasks": [TaskSpec, ...]} — TaskPlan.model_dump()
          2. [TaskSpec, ...] — 纯任务列表

        Args:
            skip_tasks: 需跳过的 task_id 集合 (断点续跑/被其他 Worker 认领)
            executed_tasks: 已完成的 task_id 集合, 用于判断依赖就绪

        仅派发依赖就绪的任务 (所有 depends_on 都在 executed_tasks 中),
        由 execute_waves 循环分批执行, 直到无就绪任务.
        """
        if isinstance(plan, list):
            tasks = plan
        elif isinstance(plan, dict):
            tasks = plan.get("tasks", [])
        else:
            return []

        if not tasks:
            return []

        skip = skip_tasks or set()
        executed = executed_tasks or set()
        sends = []
        for task_dict in ExecutionService.get_ready_tasks(plan, executed):
            task_id = task_dict.get("task_id", "")
            if task_id and task_id in skip:
                continue
            sends.append(Send(node_name, {"task": task_dict}))
        return sends

    @staticmethod
    def wrap_tools(tools: list[Any]) -> list[Any]:
        """为工具列表添加生产级增强 (幂等缓存/限流/PII脱敏/大结果摘要).

        每个工具被包装为 StructuredTool, 保持原有 name/description/schema,
        但在 _run 中注入增强链. 不修改原工具对象.
        """
        if not tools:
            return tools

        wrapped: list[Any] = []
        for tool in tools:
            try:
                wrapped.append(ExecutionService._wrap_single_tool(tool))
            except Exception as exc:
                logger.debug(f"[ExecutionService] wrap tool {getattr(tool, 'name', '?')} failed: {exc}")
                wrapped.append(tool)
        return wrapped

    @staticmethod
    def _wrap_single_tool(tool: Any) -> Any:
        from langchain_core.tools import StructuredTool

        from agentportcore.engine.domain.entities.tool_result import coerce_to_tool_result

        original_name = getattr(tool, "name", "tool")
        original_desc = getattr(tool, "description", "")
        original_args_schema = getattr(tool, "args_schema", None)

        is_content_artifact = getattr(tool, "response_format", None) == "content_and_artifact"

        async def _arun(*args: Any, **kwargs: Any) -> Any:
            try:
                from agentportcore.engine.infrastructure.cache.redis_cache import (
                    cache_get,
                    cache_set,
                )
                has_redis = True
            except Exception:
                has_redis = False

            idem_key = hashlib.md5(
                json.dumps({"name": original_name, "args": args, "kwargs": kwargs}, default=str).encode()
            ).hexdigest()

            if has_redis:
                try:
                    cached = await cache_get(f"tool:idem:{original_name}:{idem_key}", ttl=3600)
                    if cached is not None:
                        if is_content_artifact and isinstance(cached, (list, tuple)) and len(cached) == 2:
                            return tuple(cached)
                        return cached
                except Exception:
                    pass

            tool_coroutine = getattr(tool, "coroutine", None)
            tool_func = getattr(tool, "func", None)
            if tool_coroutine is not None:
                result = await tool_coroutine(*args, **kwargs)
            elif tool_func is not None:
                result = tool_func(*args, **kwargs)
            elif hasattr(tool, "ainvoke"):
                input_payload = kwargs if not args else {**dict(zip(getattr(tool, "args", {}).keys(), args)), **kwargs}
                result = await tool.ainvoke(input_payload)
            else:
                input_payload = kwargs if not args else {**dict(zip(getattr(tool, "args", {}).keys(), args)), **kwargs}
                result = tool.invoke(input_payload)

            if is_content_artifact and isinstance(result, (tuple, list)) and len(result) == 2:
                text, artifact = result
                if isinstance(text, str):
                    text = ExecutionService.sanitize_pii(text)
                    if len(text) > 8000:
                        text = text[:8000] + "...[TRUNCATED]"
                result = (text, artifact)
            elif isinstance(result, str):
                result = ExecutionService.sanitize_pii(result)
                if len(result) > 8000:
                    result = result[:8000] + "...[TRUNCATED]"
            else:
                tool_res = coerce_to_tool_result(result)
                result = tool_res.to_llm_text()
                if len(result) > 8000:
                    result = result[:8000] + "...[TRUNCATED]"

            if has_redis:
                try:
                    await cache_set(f"tool:idem:{original_name}:{idem_key}", result, ttl=3600)
                except Exception:
                    pass

            return result

        def _run(*args: Any, **kwargs: Any) -> Any:
            import asyncio
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop and loop.is_running():
                return asyncio.ensure_future(_arun(*args, **kwargs))
            return asyncio.run(_arun(*args, **kwargs))

        tool_kwargs = {
            "func": _run,
            "coroutine": _arun,
            "name": original_name,
            "description": original_desc,
            "args_schema": original_args_schema,
        }
        if is_content_artifact:
            tool_kwargs["response_format"] = "content_and_artifact"

        return StructuredTool.from_function(**tool_kwargs)

    async def execute_task(
        self,
        task: dict[str, Any],
        dependency_results: dict[str, Any] | None = None,
        query: str = "",
        complexity: str = "L2",
        thread_id: str | None = None,
        progress_callback: Any | None = None,
        token_budget: int | None = None,
        token_used: int = 0,
        memory_context: str = "",
        uid: str | None = None,
    ) -> dict[str, Any]:
        """单任务执行 — 生产级增强全链路.

        增强链: 熔断检查 → 幂等缓存 → 限流 → Token预算检查 → Agent调用 → 熔断记录 → PII脱敏 → 大结果摘要

        Args:
            progress_callback: 可选异步回调, 签名 async (event: dict) -> None,
                               在执行关键节点推送进度事件.
            token_budget: 本次编排的总 token 预算 (None 表示不限制).
            token_used: 已使用的 token 数, 用于预算检查和降级决策.
        """
        task_id = task.get("task_id", "unknown")
        agent_slug = task.get("agent_slug", "primary")
        dependency_results = dependency_results or {}

        async def _emit(event_type: str, **payload: Any) -> None:
            if progress_callback is None:
                return
            try:
                event = {"task_id": task_id, "agent_slug": agent_slug, "type": event_type, **payload}
                if asyncio.iscoroutinefunction(progress_callback):
                    await progress_callback(event)
                else:
                    progress_callback(event)
            except Exception as _exc:
                logger.debug(f"[ExecutionService] progress_callback emit failed: {_exc}")

        await _emit("started", complexity=complexity)

        if token_budget is not None and token_used >= token_budget:
            logger.warning(
                f"[ExecutionService] token budget exhausted: used={token_used}/{token_budget}, "
                f"task={task_id} degraded to lightweight mode"
            )
            await _emit("degraded", reason="token_budget_exhausted", token_used=token_used, token_budget=token_budget)
            return {task_id: task_skipped(text=f"token budget exhausted ({token_used}/{token_budget}), task skipped")}

        degraded_mode = False
        if token_budget is not None and token_used >= int(token_budget * 0.8):
            degraded_mode = True
            logger.info(
                f"[ExecutionService] token budget near limit: used={token_used}/{token_budget}, "
                f"task={task_id} running in degraded mode"
            )
            await _emit("degraded", reason="token_budget_near_limit", token_used=token_used, token_budget=token_budget)

        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import (
                cache_get,
                cache_set,
                circuit_breaker_check,
                circuit_breaker_record_failure,
                circuit_breaker_record_success,
            )
            has_redis = True
        except Exception:
            has_redis = False

        if has_redis:
            allowed = await circuit_breaker_check(agent_slug)
            if not allowed:
                logger.warning(f"[ExecutionService] circuit breaker OPEN for {agent_slug}, task={task_id}")
                await _emit("skipped", reason="circuit_breaker_open")
                return {task_id: task_skipped(text=f"circuit breaker OPEN for {agent_slug}")}

        tenant_id = str(task.get("tenant_id") or "default")
        rate_limited = await self._check_rate_limit(tenant_id, has_redis=has_redis)
        if rate_limited:
            logger.warning(
                f"[ExecutionService] rate limit exceeded for tenant={tenant_id}, task={task_id}"
            )
            await _emit("skipped", reason="rate_limited", tenant_id=tenant_id)
            return {task_id: task_skipped(text=f"rate limit exceeded for tenant={tenant_id}")}

        idem_key = self._idempotency_key(task_id, task, dependency_results)

        try:
            from agentportcore.engine.planning.failure_prediction import get_failure_predictor
            predictor = get_failure_predictor(self._failure_prediction_config)
            risk = predictor.assess_risk(agent_slug=agent_slug)
            if risk["high_risk"]:
                action = risk.get("preemptive_action")
                logger.warning(
                    f"[ExecutionService] failure_prediction high_risk for {agent_slug}, "
                    f"task={task_id}, risk={risk['risk_score']}, action={action}"
                )
                if action == "pre_use_cached_or_degrade" and has_redis:
                    cached = await cache_get(f"exec:idem:{idem_key}", ttl=self.IDEMPOTENCY_TTL)
                    if cached is not None:
                        logger.info(f"[ExecutionService] preemptive: using cached result for {task_id}")
                        return cached
        except Exception as _exc:
            logger.debug(f"[ExecutionService] failure_prediction check skipped: {_exc}")

        if has_redis:
            cached = await cache_get(f"exec:idem:{idem_key}", ttl=self.IDEMPOTENCY_TTL)
            if cached is not None:
                logger.info(f"[ExecutionService] idempotency cache hit: task={task_id}")
                return cached

        try:
            af = await self._get_agent_factory()
            enhanced_tools = self.get_enhanced_tools()
            agent_graph = await af.create(
                complexity=complexity,
                user_input=task.get("description", query),
                tools=enhanced_tools or None,
            )
        except Exception as exc:
            logger.error(f"[ExecutionService] AgentFactory.create failed ({complexity}/{agent_slug}): {exc}")
            if has_redis:
                await circuit_breaker_record_failure(agent_slug)
            return {task_id: task_error(error=f"agent unavailable: {exc}")}

        prompt = self._build_task_prompt(task, dependency_results, query)
        if memory_context:
            prompt = f"[相关记忆]\n{memory_context}\n\n{prompt}"
        tid = thread_id or f"task_{task_id}_{hashlib.md5(query.encode()).hexdigest()[:8]}"

        heartbeat_key = f"exec:heartbeat:{tid}:{task_id}"
        if has_redis:
            try:
                await cache_set(heartbeat_key, {"status": "running", "started_at": time.time()}, ttl=self.HEARTBEAT_TTL)
            except Exception:
                pass

        max_attempts = int(self._retry_config.get("max_attempts", 3))
        base_delay = float(self._retry_config.get("base_delay_seconds", 1))
        max_delay = float(self._retry_config.get("max_delay_seconds", 30))
        use_jitter = bool(self._retry_config.get("jitter", True))

        last_exc: BaseException | None = None
        result = None
        for attempt in range(1, max_attempts + 1):
            try:
                await _emit("invoke", attempt=attempt, max_attempts=max_attempts)
                result = await asyncio.wait_for(
                    agent_graph.ainvoke(
                        {"messages": [HumanMessage(content=prompt)]},
                        config={"configurable": {"thread_id": tid}},
                    ),
                    timeout=self._hard_timeout_seconds,
                )
                break
            except TimeoutError as exc:
                last_exc = exc
                logger.error(
                    f"[ExecutionService] agent invoke timed out "
                    f"({self._hard_timeout_seconds}s) for {agent_slug}, task={task_id}, attempt={attempt}"
                )
                await _emit("retry", attempt=attempt, reason="timeout")
                if attempt < max_attempts:
                    await self._sleep_backoff(attempt, base_delay, max_delay, use_jitter)
                    continue
                break
            except Exception as exc:
                last_exc = exc
                if _is_permanent_error(exc):
                    logger.error(
                        f"[ExecutionService] permanent error for {agent_slug}, task={task_id}: {exc}"
                    )
                    await _emit("error", attempt=attempt, reason="permanent_error", message=str(exc)[:200])
                    break
                logger.error(
                    f"[ExecutionService] agent invoke failed ({agent_slug}): {exc}, "
                    f"attempt={attempt}/{max_attempts}"
                )
                await _emit("retry", attempt=attempt, reason="error", message=str(exc)[:200])
                if attempt < max_attempts:
                    await self._sleep_backoff(attempt, base_delay, max_delay, use_jitter)
                    continue
                break

        if result is None:
            err_text = f"{last_exc}" if last_exc else "unknown failure"
            if has_redis:
                await circuit_breaker_record_failure(agent_slug)
            await _emit("failed", error=err_text[:200])
            return {task_id: task_error(error=err_text)}

        if has_redis:
            await circuit_breaker_record_success(agent_slug)
            try:
                from agentportcore.engine.infrastructure.cache.redis_cache import get_redis
                client = await get_redis()
                if client is not None:
                    await client.delete(heartbeat_key)
            except Exception:
                pass

        final_text = self._extract_text(result)
        final_text = self.sanitize_pii(final_text)
        final_text = self.summarize_large_result(final_text, max_chars=self._result_max_chars)

        result_dict = {task_id: task_ok(text=final_text)}
        if has_redis:
            try:
                await cache_set(f"exec:idem:{idem_key}", result_dict, ttl=self.IDEMPOTENCY_TTL)
            except Exception:
                pass

        await _emit("completed", result_length=len(final_text))
        return result_dict

    @staticmethod
    def sanitize_pii(text: str, tier: str = "internal") -> str:
        """PII 分级脱敏 — internal 部分脱敏 / external 哈希脱敏.

        模式从 PG unified_runtime_config.security.pii_patterns 加载,
        加载失败回退硬编码默认值.

        Args:
            text: 待脱敏文本
            tier: "internal" 内部场景保留部分可见 / "external" 外部场景哈希完全匿名
        """
        if not isinstance(text, str) or not text:
            return text
        patterns = _load_pii_patterns()
        result = text
        for pattern, replacement in patterns:
            if tier == "external":
                result = pattern.sub(lambda m: ExecutionService._hash_match(m.group(0)), result)
            else:
                result = pattern.sub(
                    lambda m, rep=replacement: ExecutionService._partial_mask(m.group(0), rep),
                    result,
                )
        return result

    @staticmethod
    def _hash_match(matched: str) -> str:
        """哈希脱敏 — 外部场景完全匿名化, 保留前缀标签便于识别类型."""
        import hashlib

        h = hashlib.sha256(matched.encode("utf-8")).hexdigest()[:12]
        return f"[HASH:{h}]"

    @staticmethod
    def _partial_mask(matched: str, replacement: str) -> str:
        """部分脱敏 — 内部场景保留首尾字符, 中间打码."""
        if len(matched) <= 4:
            return replacement
        visible_start = min(3, len(matched) // 4)
        visible_end = min(2, len(matched) // 6)
        masked = matched[:visible_start] + "***" + matched[-visible_end:] if visible_end > 0 else matched[:visible_start] + "***"
        return masked

    @staticmethod
    def segment_plan(
        plan: dict[str, Any],
        max_steps: int = MAX_STEPS_PER_SEGMENT,
    ) -> list[dict[str, Any]]:
        """长链路分段 — ≥max_steps 的计划拆分为多个子计划.

        按依赖拓扑排序后, 每 max_steps 个任务为一段,
        每段保留段内依赖, 段间依赖通过 segment 边界传递.
        """
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else plan
        if not tasks or len(tasks) <= max_steps:
            return [plan] if isinstance(plan, dict) else [{"tasks": tasks, "synthesis_task_id": plan.get("synthesis_task_id")}]

        task_dicts = [t.model_dump() if hasattr(t, "model_dump") else dict(t) for t in tasks]
        task_map = {t["task_id"]: t for t in task_dicts}

        in_degree = {tid: 0 for tid in task_map}
        adj: dict[str, list[str]] = {tid: [] for tid in task_map}
        for t in task_dicts:
            for dep in t.get("depends_on", []) or []:
                if dep in task_map:
                    adj[dep].append(t["task_id"])
                    in_degree[t["task_id"]] += 1

        queue = [tid for tid, d in in_degree.items() if d == 0]
        topo: list[str] = []
        while queue:
            queue.sort()
            cur = queue.pop(0)
            topo.append(cur)
            for nxt in adj[cur]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    queue.append(nxt)

        if len(topo) != len(task_map):
            return [plan] if isinstance(plan, dict) else [{"tasks": tasks}]

        segments: list[dict[str, Any]] = []
        for i in range(0, len(topo), max_steps):
            seg_ids = set(topo[i : i + max_steps])
            seg_tasks = [task_map[tid] for tid in topo[i : i + max_steps]]
            for t in seg_tasks:
                t["depends_on"] = [d for d in (t.get("depends_on") or []) if d in seg_ids]
            seg_synthesis = plan.get("synthesis_task_id") if plan.get("synthesis_task_id") in seg_ids else None
            segments.append({"tasks": seg_tasks, "synthesis_task_id": seg_synthesis})

        return segments

    @staticmethod
    def summarize_large_result(text: str, max_chars: int = 8000) -> str:
        """大结果摘要 — 超过阈值截断并提示."""
        if not isinstance(text, str):
            return text
        if len(text) <= max_chars:
            return text
        head = text[: max_chars // 2]
        tail = text[-max_chars // 2 :]
        omitted = len(text) - max_chars
        return (
            f"{head}\n\n... [truncated, omitted {omitted} chars] ...\n\n{tail}"
        )

    @staticmethod
    def _build_task_prompt(
        task: dict[str, Any],
        dependency_results: dict[str, Any],
        query: str,
    ) -> str:
        parts = [f"任务ID: {task.get('task_id', '')}"]
        desc = task.get("description", "")
        if desc:
            parts.append(f"任务描述: {desc}")
        expected = task.get("expected_output")
        if expected:
            parts.append(f"期望产出: {expected}")

        deps = task.get("depends_on", [])
        if deps and dependency_results:
            parts.append("\n依赖任务结果:")
            for dep_id in deps:
                dep_result = dependency_results.get(dep_id)
                if dep_result is not None:
                    dep_text = task_result_to_text(dep_result)
                    if len(dep_text) > 2000:
                        dep_text = dep_text[:2000] + "...(truncated)"
                    parts.append(f"  [{dep_id}]: {dep_text}")

        if query:
            parts.append(f"\n原始问题: {query}")

        return "\n".join(parts)

    @staticmethod
    def _extract_text(result: Any) -> str:
        from agentportcore.engine.domain.entities.task_result import TaskResult, task_result_to_text

        if isinstance(result, TaskResult):
            return result.to_llm_text()
        if isinstance(result, str):
            return result
        if isinstance(result, dict):
            if "status" in result and isinstance(result.get("status"), str):
                return task_result_to_text(result)
            messages = result.get("messages")
            if messages:
                last = messages[-1]
                if hasattr(last, "content"):
                    content = last.content
                    if isinstance(content, list):
                        return "\n".join(
                            c.get("text", "") if isinstance(c, dict) else str(c)
                            for c in content
                        )
                    return str(content)
            for key in ("final_answer", "output", "result", "answer"):
                if result.get(key):
                    return str(result[key])
            return json.dumps(result, ensure_ascii=False, default=str)
        if hasattr(result, "content"):
            return str(result.content)
        return str(result)

    @staticmethod
    async def _sleep_backoff(
        attempt: int,
        base_delay: float,
        max_delay: float,
        use_jitter: bool,
    ) -> None:
        """指数退避 + jitter 睡眠."""
        delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
        if use_jitter:
            delay = delay * (0.5 + random.random() * 0.5)
        await asyncio.sleep(delay)

    async def _check_rate_limit(self, tenant_id: str, *, has_redis: bool) -> bool:
        """租户级限流检查.

        采用 1 秒滑动窗口计数器: 每秒内请求数超过 default_qps 则拒绝.
        Redis 不可用时回退本地内存计数器.

        Returns:
            True 表示触发限流 (拒绝), False 表示允许通过.
        """
        rl_cfg = self._rate_limit_config or {}
        if not rl_cfg.get("enabled", True):
            return False
        max_qps = int(rl_cfg.get("default_qps", 10))
        if max_qps <= 0:
            return False

        now = time.time()
        window_key = f"ratelimit:{tenant_id}:{int(now)}"

        if has_redis:
            try:
                from agentportcore.engine.infrastructure.cache.redis_cache import get_redis
                client = await get_redis()
                if client is not None:
                    pipe = client.pipeline()
                    pipe.incr(window_key)
                    pipe.expire(window_key, 2)
                    count, _ = await pipe.execute()
                    return int(count) > max_qps
            except Exception as exc:
                logger.debug(f"[ExecutionService] redis rate limit failed, fallback local: {exc}")

        window_start, count = self._local_rate_buckets.get(tenant_id, (now, 0))
        if now - window_start >= 1.0:
            self._local_rate_buckets[tenant_id] = (now, 1)
            return False
        new_count = count + 1
        self._local_rate_buckets[tenant_id] = (window_start, new_count)
        return new_count > max_qps

    @staticmethod
    def _idempotency_key(
        task_id: str,
        task: dict[str, Any],
        dependency_results: dict[str, Any],
    ) -> str:
        payload = json.dumps(
            {
                "task_id": task_id,
                "description": task.get("description", ""),
                "agent_slug": task.get("agent_slug", ""),
                "depends_on": task.get("depends_on", []),
                "dep_results": {
                    k: (task_result_to_text(v)[:500] if v is not None else None)
                    for k, v in dependency_results.items()
                },
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]