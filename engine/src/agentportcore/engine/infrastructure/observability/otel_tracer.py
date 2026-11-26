"""OpenTelemetry + LangSmith 可观测性集成

2026 年生产部署标配：全链路追踪。
AgentPortCore 的层级结构天然适合 OTel Span：

  ┌─ Run (trace_id = run_id)
  │  ├─ Agent (span = agent_slug)
  │  │  ├─ LLM Call (input_tokens, output_tokens, latency)
  │  │  ├─ Tool Call (tool_name, args_hash, latency)
  │  │  └─ SubAgent (child span, parent_span = parent_run_id)
  │  └─ DAG (span = dag_plan)
  │     ├─ Wave 1 (parallel nodes)
  │     │  └─ Node (child span per node)
  │     └─ Wave 2 ...

OTel 优势：
- 与 2026 年所有主流 APM 工具无缝对接（Jaeger, OTLP, Datadog）
- AgentPortCore 内置 metrics 系统自动导出为 OTel Counter/Gauge/Histogram
- LangSmith 可选：LangChain 生态专业调试平台
"""

from __future__ import annotations

import asyncio
import contextvars
import os
import threading
import time
from typing import Any

from loguru import logger

_current_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)
_current_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("span_id", default=None)

_current_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_run_id", default=None)
_langsmith_main_loop: asyncio.AbstractEventLoop | None = None
_langsmith_cb_lock = threading.Lock()


class SimpleSpan:
    """轻量 Span 实现（OTel 可用时自动升级为真正的 OTel Span）"""

    def __init__(
        self,
        name: str,
        *,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.trace_id = trace_id or _current_trace_id.get() or f"trace_{int(time.time() * 1000):x}"
        self.parent_span_id = parent_span_id
        self.span_id = f"span_{int(time.time() * 1000000) % 0xFFFF:x}_{hash(name) % 0xFFF:x}"
        self.attributes = attributes or {}
        self.start_time = time.time()
        self.end_time: float | None = None
        self.events: list[dict[str, Any]] = []
        self.status = "OK"

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def add_event(self, name: str, attributes: dict[str, Any] | None = None) -> None:
        self.events.append({"name": name, "time": time.time(), "attributes": attributes or {}})

    def record_exception(self, exc: Exception) -> None:
        self.status = "ERROR"
        self.attributes["error.type"] = type(exc).__name__
        self.attributes["error.message"] = str(exc)[:500]
        self.add_event("exception", {"type": type(exc).__name__, "message": str(exc)[:300]})

    def end(self) -> None:
        self.end_time = time.time()
        self.set_attribute("duration_ms", (self.end_time - self.start_time) * 1000)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": (self.end_time - self.start_time) * 1000 if self.end_time else None,
            "attributes": self.attributes,
            "events": self.events,
            "status": self.status,
        }


class OTelTracer:
    """可观测性 Tracer（支持原生 OTel + LangSmith + SimpleTracer fallback）"""

    def __init__(self) -> None:
        self._enabled = False
        self._provider: Any = None
        self._span_stack: list[SimpleSpan] = []
        self._spans: dict[str, list[SimpleSpan]] = {}
        self._mode = "simple"

    def initialize(self, mode: str = "simple") -> None:
        self._mode = mode
        if mode == "none":
            self._enabled = False
            return

        try:
            if mode in ("jaeger", "otlp", "console"):
                self._init_otel(mode)
                self._mode = mode
                self._enabled = True
                logger.info(f"OTel tracer initialized: mode={mode}")
                return
        except Exception as exc:
            logger.warning(f"OTel native init failed, fallback to simple: {exc}")

        self._mode = "simple"
        self._enabled = True

    def _init_otel(self, exporter: str) -> None:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

        provider = TracerProvider()

        if exporter == "console":
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        elif exporter in ("jaeger", "otlp"):
            try:
                from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

                _endpoint = (
                    os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
                    or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
                    or "http://localhost:4317"
                )
                _insecure = os.environ.get("OTEL_EXPORTER_OTLP_INSECURE", "true").lower() in ("1", "true", "yes")
                otlp_exporter = OTLPSpanExporter(endpoint=_endpoint, insecure=_insecure)
                provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
                logger.info(f"OTLP trace exporter initialized: endpoint={_endpoint}, insecure={_insecure}")
            except ImportError:
                logger.warning("opentelemetry-exporter-otlp not installed, falling back to ConsoleSpanExporter")
                provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

        trace.set_tracer_provider(provider)
        self._provider = trace.get_tracer(__name__)

    def start_span(
        self,
        name: str,
        *,
        trace_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan:
        parent_id = _current_span_id.get()
        span = SimpleSpan(
            name=name,
            trace_id=trace_id,
            parent_span_id=parent_id,
            attributes=attributes,
        )

        token1 = _current_trace_id.set(span.trace_id)
        token2 = _current_span_id.set(span.span_id)

        span._token1 = token1
        span._token2 = token2
        self._span_stack.append(span)
        self._spans.setdefault(span.trace_id, []).append(span)

        return span

    def end_span(self, span: SimpleSpan) -> None:
        span.end()
        if hasattr(span, "_token1"):
            try:
                _current_trace_id.reset(span._token1)
            except Exception:
                pass
        if hasattr(span, "_token2"):
            try:
                _current_span_id.reset(span._token2)
            except Exception:
                pass
        if self._span_stack and self._span_stack[-1] is span:
            self._span_stack.pop()

    def end_span_safe(self, span: SimpleSpan) -> None:
        """Context-unsafe end — 跳过 ContextVar reset (用于跨 context 回调)."""
        span.end()
        self._span_stack = [s for s in self._span_stack if s is not span]

    def get_current_trace_id(self) -> str | None:
        return _current_trace_id.get()

    def get_trace_spans(self, trace_id: str) -> list[dict[str, Any]]:
        spans = self._spans.get(trace_id, [])
        return [s.to_dict() for s in spans]

    def get_mode(self) -> str:
        return self._mode

    def flush(self) -> None:
        pass


tracer = OTelTracer()


def traced(
    name: str,
    *,
    attr_keys: tuple[str, ...] | list[str] | None = None,
    extract_attrs: Any | None = None,
):
    """OTel span 装饰器，同时支持 sync 与 async 函数。

    用法:
        @traced("vector_store.upsert", attr_keys=("table_name",))
        async def upsert(self, table_name, chunks, ...): ...

        @traced("llm.call", extract_attrs=lambda args, kwargs, result: {"model": args[1]})
        async def chat(self, model, prompt, ...): ...
    """
    import asyncio
    import functools
    import inspect

    def _decorator(func: Any) -> Any:
        is_async = inspect.iscoroutinefunction(func)

        def _build_attrs(args: tuple, kwargs: dict, result: Any = None) -> dict[str, Any]:
            attrs: dict[str, Any] = {}
            if attr_keys:
                sig = inspect.signature(func)
                try:
                    bound = sig.bind_partial(*args, **kwargs)
                    for k in attr_keys:
                        if k in bound.arguments:
                            v = bound.arguments[k]
                            if isinstance(v, (list, tuple, dict)):
                                attrs[f"{k}_len"] = len(v)
                            else:
                                attrs[k] = v
                except (TypeError, ValueError):
                    pass
            if extract_attrs is not None:
                try:
                    extra = extract_attrs(args, kwargs, result)
                    if isinstance(extra, dict):
                        attrs.update(extra)
                except Exception:
                    pass
            return attrs

        if is_async:

            @functools.wraps(func)
            async def _async_wrapper(*args, **kwargs):
                span = tracer.start_span(name, attributes=_build_attrs(args, kwargs))
                try:
                    result = await func(*args, **kwargs)
                    return result
                except Exception as exc:
                    span.record_exception(exc)
                    raise
                finally:
                    tracer.end_span(span)

            return _async_wrapper

        @functools.wraps(func)
        def _sync_wrapper(*args, **kwargs):
            span = tracer.start_span(name, attributes=_build_attrs(args, kwargs))
            try:
                return func(*args, **kwargs)
            except Exception as exc:
                span.record_exception(exc)
                raise
            finally:
                tracer.end_span(span)

        return _sync_wrapper

    return _decorator


class RunTraceContext:
    """Run 级别的 Trace 上下文管理器

    用法:
        async with RunTraceContext(run_id="xxx", agent_slug="ChatbotAgent") as trace:
            span = trace.start_span("llm_call", {"model": "gpt-4o"})
            ...
            span.end()
    """

    def __init__(self, run_id: str, *, agent_slug: str | None = None, attributes: dict[str, Any] | None = None) -> None:
        self.run_id = run_id
        self.agent_slug = agent_slug
        self.attributes = attributes or {}
        self._run_span: SimpleSpan | None = None

    async def __aenter__(self) -> RunTraceContext:
        attrs = {"run_id": self.run_id, "agent_slug": self.agent_slug or "unknown", **self.attributes}
        self._run_span = tracer.start_span(f"run.{self.run_id}", trace_id=self.run_id, attributes=attrs)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._run_span:
            if exc_val:
                self._run_span.record_exception(exc_val)
            self._run_span.end()
            tracer.end_span(self._run_span)

    def start_span(self, name: str, attributes: dict[str, Any] | None = None) -> SimpleSpan:
        return tracer.start_span(name, attributes=attributes)

    @property
    def trace_id(self) -> str:
        return self.run_id


def set_langsmith_main_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    global _langsmith_main_loop
    _langsmith_main_loop = loop


class LangSmithCircuitBreaker:
    """LangSmith 熔断器：双层熔断策略，不影响主执行流程。

    第一层（对话级）：单次对话累积 2 次 429 限流后，对当前 run 禁用 tracing。
    第二层（日级）：单日累积 5 次 429 限流后，当天全局关闭 LangSmith，次日自动恢复。

    工作原理：
    - 挂载到 langsmith Client 的 tracing_error_callback 上
    - 按 run_id 维度累积对话级 429 次数，按日期累积日级 429 次数
    - 触发熔断后：
      1. 设置 LANGCHAIN_TRACING_V2=false 防止新 tracer 创建
      2. 设置 _GLOBAL_TRACING_ENABLED=False
      3. patch Client._create_run 为 no-op，停止向队列喂数据
      4. 通过 event_bus 向前端推送 system_warning 事件
    - 日级熔断会在次日（日期变化）自动重置，恢复 LangSmith
    """

    def __init__(self, run_threshold: int = 2, daily_threshold: int = 5) -> None:
        self._run_threshold = run_threshold
        self._daily_threshold = daily_threshold
        self._429_counts: dict[str, int] = {}
        self._open_run_ids: set[str] = set()
        self._notified_run_ids: set[str] = set()
        self._daily_count = 0
        self._daily_date: str | None = None
        self._daily_open = False
        self._daily_notified = False
        self._original_create_run: Any = None
        self._active_run_id: str | None = None

    @property
    def is_open(self) -> bool:
        return self._daily_open or bool(self._open_run_ids)

    @property
    def is_daily_open(self) -> bool:
        return self._daily_open

    def set_active_run(self, run_id: str) -> None:
        self._active_run_id = run_id

    def install(self, client: Any) -> None:
        try:
            from langsmith.client import Client

            self._original_create_run = Client._create_run

            def _guarded_create_run(client_self: Any, *args: Any, **kwargs: Any) -> Any:
                if self._daily_open:
                    return None
                run_id = _current_run_id.get() or self._active_run_id
                if run_id and run_id in self._open_run_ids:
                    return None
                return self._original_create_run(client_self, *args, **kwargs)

            Client._create_run = _guarded_create_run
            client._tracing_error_callback = self._on_error
            logger.info("[LangSmithCircuitBreaker] installed on langsmith client")
        except Exception as exc:
            logger.warning(f"[LangSmithCircuitBreaker] install failed: {exc}")

    def _today(self) -> str:
        from datetime import date

        return date.today().isoformat()

    def _rollover_if_new_day(self) -> None:
        today = self._today()
        if self._daily_date != today:
            if self._daily_open:
                logger.info(
                    f"[LangSmithCircuitBreaker] new day detected ({today}), "
                    "re-enabling LangSmith tracing after daily circuit break."
                )
                try:
                    os.environ["LANGSMITH_TRACING_V2"] = "true"
                except Exception:
                    pass
                try:
                    from langsmith._internal import _context

                    _context._GLOBAL_TRACING_ENABLED = None
                except Exception:
                    pass
            self._daily_count = 0
            self._daily_date = today
            self._daily_open = False
            self._daily_notified = False

    def _on_error(self, error: Exception) -> None:
        from langsmith.utils import LangSmithRateLimitError

        if not isinstance(error, LangSmithRateLimitError):
            return

        run_id = self._active_run_id or _current_run_id.get() or "_global"
        with _langsmith_cb_lock:
            self._rollover_if_new_day()
            if self._daily_open:
                return

            self._daily_count += 1
            daily_count = self._daily_count
            logger.warning(
                f"[LangSmithCircuitBreaker] 429 rate limit detected "
                f"(run={run_id}, daily={daily_count}/{self._daily_threshold})"
            )

            if daily_count >= self._daily_threshold:
                self._trip_daily(run_id)
                return

            self._429_counts[run_id] = self._429_counts.get(run_id, 0) + 1
            run_count = self._429_counts[run_id]
            if run_count >= self._run_threshold:
                self._trip_run(run_id)

    def _trip_run(self, run_id: str) -> None:
        if run_id in self._open_run_ids:
            return
        self._open_run_ids.add(run_id)
        logger.error(
            f"[LangSmithCircuitBreaker] RUN CIRCUIT OPEN — LangSmith tracing disabled for run={run_id} "
            f"after {self._run_threshold} cumulative 429 errors. Main execution continues."
        )
        self._notify_frontend(run_id, "LangSmith 429 限流，当前对话追踪已暂停")

    def _trip_daily(self, run_id: str) -> None:
        if self._daily_open:
            return
        self._daily_open = True
        logger.error(
            "[LangSmithCircuitBreaker] DAILY CIRCUIT OPEN — LangSmith tracing disabled for the rest of "
            f"the day after {self._daily_threshold} cumulative 429 errors. "
            "Will auto-recover tomorrow. Main execution continues."
        )
        try:
            os.environ["LANGSMITH_TRACING_V2"] = "false"
        except Exception:
            pass
        try:
            from langsmith._internal import _context

            _context._GLOBAL_TRACING_ENABLED = False
        except Exception:
            pass
        self._notify_frontend(run_id, "LangSmith 429 限流，今日追踪已关闭，次日恢复", is_daily=True)

    def _notify_frontend(self, run_id: str, message: str, *, is_daily: bool = False) -> None:
        if is_daily:
            if self._daily_notified:
                return
            self._daily_notified = True
        else:
            if run_id in self._notified_run_ids:
                return
            self._notified_run_ids.add(run_id)
        loop = _langsmith_main_loop
        if loop is None or loop.is_closed():
            return
        try:
            from agentportcore.engine.application.deps import event_bus

            coro = event_bus.publish(
                run_id,
                "system_warning",
                {"type": "langsmith_rate_limited", "message": message},
                namespace="wf",
            )
            asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception as exc:
            logger.debug(f"[LangSmithCircuitBreaker] notify failed: {exc}")

    def reset_run(self, run_id: str) -> None:
        if self._active_run_id == run_id:
            self._active_run_id = None
        self._open_run_ids.discard(run_id)
        self._429_counts.pop(run_id, None)
        self._notified_run_ids.discard(run_id)


_langsmith_breaker = LangSmithCircuitBreaker()


def set_langsmith_active_run(run_id: str) -> None:
    _langsmith_breaker.set_active_run(run_id)


def reset_langsmith_run(run_id: str) -> None:
    _langsmith_breaker.reset_run(run_id)


def setup_langsmith(*, api_key: str | None = None, project: str = "agentportcore") -> bool:
    """可选：启用 LangSmith 集成（LangChain 生态专业调试平台）

    LangSmith 在 2026 年已成为 LangGraph 生产部署的标配调试工具。
    AgentPortCore 作为平台级产品，应该支持但不强依赖。
    """
    try:
        os.environ["LANGSMITH_TRACING_V2"] = "true"
        if api_key:
            os.environ["LANGSMITH_API_KEY"] = api_key
        os.environ["LANGSMITH_PROJECT"] = project

        try:
            from langsmith.run_trees import get_cached_client

            client = get_cached_client()
            _langsmith_breaker.install(client)
        except Exception as exc:
            logger.warning(f"[LangSmithCircuitBreaker] client install skipped: {exc}")

        logger.info(f"LangSmith enabled: project={project}")
        return True
    except Exception as exc:
        logger.warning(f"LangSmith setup failed: {exc}")
        return False


class OpenTelemetrySetup:
    """OTel 全链路初始化

    生产部署统一入口：一次 setup() 完成 TracerProvider + FastAPI/SQLAlchemy 自动埋点。
    """

    @staticmethod
    def setup(app: Any | None = None) -> bool:
        try:
            from opentelemetry import trace
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            resource = Resource.create({"service.name": "agentportcore"})
            provider = TracerProvider(resource=resource)
            trace.set_tracer_provider(provider)

            try:
                from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

                if app is not None:
                    FastAPIInstrumentor.instrument_app(app)
            except ImportError:
                pass

            try:
                from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

                SQLAlchemyInstrumentor.instrument()
            except ImportError:
                pass

            return True
        except ImportError:
            return False


def setup_langfuse(
    *, public_key: str | None = None, secret_key: str | None = None, base_url: str = "http://localhost:3001"
) -> bool:
    """可选：启用 Langfuse 集成（开源 LangSmith 替代）

    Langfuse 2026 年已成为 LangSmith 的主流开源替代，提供等价的 Trace UI / Eval /
    Datasets / Experiments 能力，支持 OTel ingestion。
    与 LangSmith 互斥，同时设置时 LangSmith 优先。
    """
    import os

    if not public_key or not secret_key:
        logger.warning("Langfuse requires LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
        return False
    try:
        os.environ["LANGFUSE_PUBLIC_KEY"] = public_key
        os.environ["LANGFUSE_SECRET_KEY"] = secret_key
        os.environ.setdefault("LANGFUSE_HOST", base_url)
        try:
            from agentportcore.evaluation import langfuse_client

            langfuse_client.reset_client()
            if langfuse_client.get_client(force=True) is None:
                logger.warning("Langfuse setup failed: client init/auth returned None")
                return False
        except ImportError:
            logger.info("agentportcore-evaluation langfuse client unavailable, OTel path available")
        logger.info(f"Langfuse enabled: base_url={base_url}")
        return True
    except Exception as exc:
        logger.warning(f"Langfuse setup failed: {exc}")
        return False


def inject_tracecontext_to_a2a(headers: dict[str, Any], trace_id: str | None = None) -> dict[str, Any]:
    """向 A2A 请求头注入 W3C Trace Context (traceparent/tracestate)。

    用于多 Agent 跨进程 trace 链路关联。
    格式: traceparent: 00-{trace_id}-{span_id}-{trace_flags}

    run_id/trace_id 可能是任意字符串, 这里统一 hash 转 32 位 hex 满足 OTel 标准。
    """
    import hashlib
    import uuid

    raw = trace_id or uuid.uuid4().hex
    tid = hashlib.sha256(raw.encode()).hexdigest()[:32]
    sid = uuid.uuid4().hex[:16]
    headers["traceparent"] = f"00-{tid}-{sid}-01"
    headers["tracestate"] = f"agentportcore=v1;run={raw[:24]}"
    return headers


def extract_tracecontext_from_a2a(headers: dict[str, Any]) -> dict[str, str | None]:
    """从 A2A 响应头提取 W3C Trace Context。"""
    traceparent = headers.get("traceparent", "") if isinstance(headers, dict) else ""
    tracestate = headers.get("tracestate", "") if isinstance(headers, dict) else ""
    result: dict[str, str | None] = {"trace_id": None, "span_id": None, "trace_flags": None}

    if traceparent and traceparent.startswith("00-"):
        parts = traceparent.split("-")
        if len(parts) >= 4:
            result["trace_id"] = parts[1]
            result["span_id"] = parts[2]
            result["trace_flags"] = parts[3]
    result["tracestate"] = tracestate
    return result


class Phase28SixLayerSpanBuilder:
    """Phase 28: Run→Supervisor→Wave→Node→Replanner→Reflection 六层 Span 构建器.

    与 OTelTracer (Phase 24 已存在) 协同工作:
      - OTelTracer 负责底层 SimpleSpan 创建/结束/trace context 管理
      - 本类负责 Phase 28 六层 Span 的标准化命名/属性/baggage 传播
    """

    SPAN_LAYER_RUN = "run"
    SPAN_LAYER_SUPERVISOR = "supervisor"
    SPAN_LAYER_WAVE = "wave"
    SPAN_LAYER_NODE = "node"
    SPAN_LAYER_REPLANNER = "replanner"
    SPAN_LAYER_REFLECTION = "reflection"

    _LAYER_ORDER: tuple[str, ...] = (
        SPAN_LAYER_RUN,
        SPAN_LAYER_SUPERVISOR,
        SPAN_LAYER_WAVE,
        SPAN_LAYER_NODE,
        SPAN_LAYER_REPLANNER,
        SPAN_LAYER_REFLECTION,
    )

    def __init__(
        self,
        *,
        enabled: bool = True,
        baggage_propagation: bool = False,
        active_layers: set[str] | None = None,
    ) -> None:
        self.enabled = enabled
        self.baggage_propagation = baggage_propagation
        self.active_layers = active_layers or set(self._LAYER_ORDER)
        self._run_span: SimpleSpan | None = None
        self._supervisor_span: SimpleSpan | None = None
        self._wave_spans: dict[int, SimpleSpan] = {}
        self._node_spans: dict[str, SimpleSpan] = {}
        self._replanner_spans: dict[int, SimpleSpan] = {}
        self._reflection_spans: dict[int, SimpleSpan] = {}
        self._baggage: dict[str, str] = {}

    def _should_create(self, layer: str) -> bool:
        return self.enabled and layer in self.active_layers

    def start_run_span(
        self,
        run_id: str,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        complexity_level: str = "L2",
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._should_create(self.SPAN_LAYER_RUN):
            return None
        attrs = {
            "phase": self.SPAN_LAYER_RUN,
            "run_id": run_id,
            "user_id": user_id or "anonymous",
            "session_id": session_id or run_id,
            "complexity_level": complexity_level,
        }
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.run.{run_id}", trace_id=run_id, attributes=attrs)
        self._run_span = span
        if self.baggage_propagation:
            self._baggage = {"run_id": run_id, "session_id": session_id or run_id}
        return span

    def end_run_span(self, success: bool, error: str | None = None) -> None:
        if self._run_span is None:
            return
        self._run_span.set_attribute("run.success", success)
        if error:
            self._run_span.set_attribute("run.error", error[:500])
        tracer.end_span(self._run_span)
        self._run_span = None

    def start_supervisor_span(
        self,
        *,
        iteration: int,
        decision: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._should_create(self.SPAN_LAYER_SUPERVISOR):
            return None
        attrs = {
            "phase": self.SPAN_LAYER_SUPERVISOR,
            "iteration": iteration,
            "decision": decision or "pending",
        }
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.supervisor.iter{iteration}", attributes=attrs)
        self._supervisor_span = span
        return span

    def end_supervisor_span(
        self,
        *,
        decision: str,
        rationale: str = "",
        replan_count: int = 0,
    ) -> None:
        if self._supervisor_span is None:
            return
        self._supervisor_span.set_attribute("decision", decision)
        self._supervisor_span.set_attribute("replan_count", replan_count)
        self._supervisor_span.add_event("supervisor_decision", {"decision": decision, "rationale": rationale[:200]})
        tracer.end_span(self._supervisor_span)
        self._supervisor_span = None

    def start_wave_span(
        self,
        wave_index: int,
        *,
        node_ids: list[str] | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._should_create(self.SPAN_LAYER_WAVE):
            return None
        attrs = {
            "phase": self.SPAN_LAYER_WAVE,
            "wave_index": wave_index,
            "node_count": len(node_ids) if node_ids else 0,
        }
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.wave.{wave_index}", attributes=attrs)
        self._wave_spans[wave_index] = span
        return span

    def end_wave_span(
        self,
        wave_index: int,
        *,
        completed: int = 0,
        failed: int = 0,
        skipped: int = 0,
        elapsed_ms: float = 0.0,
    ) -> None:
        span = self._wave_spans.pop(wave_index, None)
        if span is None:
            return
        span.set_attribute("wave.completed", completed)
        span.set_attribute("wave.failed", failed)
        span.set_attribute("wave.skipped", skipped)
        span.set_attribute("wave.elapsed_ms", elapsed_ms)
        tracer.end_span(span)

    def start_node_span(
        self,
        node_id: str,
        *,
        agent_slug: str = "",
        execution_mode: str = "",
        wave_index: int = 0,
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._should_create(self.SPAN_LAYER_NODE):
            return None
        attrs = {
            "phase": self.SPAN_LAYER_NODE,
            "node_id": node_id,
            "agent_slug": agent_slug,
            "execution_mode": execution_mode,
            "wave_index": wave_index,
        }
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.node.{node_id}", attributes=attrs)
        self._node_spans[node_id] = span
        return span

    def end_node_span(
        self,
        node_id: str,
        *,
        success: bool,
        latency_ms: float = 0.0,
        error: str | None = None,
        output_key: str | None = None,
    ) -> None:
        span = self._node_spans.pop(node_id, None)
        if span is None:
            return
        span.set_attribute("node.success", success)
        span.set_attribute("node.latency_ms", latency_ms)
        if error:
            span.set_attribute("node.error", error[:500])
        if output_key:
            span.set_attribute("node.output_key", output_key)
        tracer.end_span(span)

    def start_replanner_span(
        self,
        *,
        iteration: int,
        strategy: str = "",
        failure_node_ids: list[str] | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._should_create(self.SPAN_LAYER_REPLANNER):
            return None
        attrs = {
            "phase": self.SPAN_LAYER_REPLANNER,
            "iteration": iteration,
            "strategy": strategy,
            "failure_count": len(failure_node_ids) if failure_node_ids else 0,
        }
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.replanner.iter{iteration}", attributes=attrs)
        self._replanner_spans[iteration] = span
        return span

    def end_replanner_span(
        self,
        iteration: int,
        *,
        patch_count: int = 0,
        conflict_count: int = 0,
        applied: bool = False,
        elapsed_ms: float = 0.0,
    ) -> None:
        span = self._replanner_spans.pop(iteration, None)
        if span is None:
            return
        span.set_attribute("replanner.patch_count", patch_count)
        span.set_attribute("replanner.conflict_count", conflict_count)
        span.set_attribute("replanner.applied", applied)
        span.set_attribute("replanner.elapsed_ms", elapsed_ms)
        tracer.end_span(span)

    def start_reflection_span(
        self,
        *,
        iteration: int,
        reflection_type: str = "cognitive",
        attributes: dict[str, Any] | None = None,
    ) -> SimpleSpan | None:
        if not self._should_create(self.SPAN_LAYER_REFLECTION):
            return None
        attrs = {
            "phase": self.SPAN_LAYER_REFLECTION,
            "iteration": iteration,
            "reflection_type": reflection_type,
        }
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.reflection.iter{iteration}", attributes=attrs)
        self._reflection_spans[iteration] = span
        return span

    def end_reflection_span(
        self,
        iteration: int,
        *,
        insight_count: int = 0,
        plan_patch_generated: bool = False,
        elapsed_ms: float = 0.0,
    ) -> None:
        span = self._reflection_spans.pop(iteration, None)
        if span is None:
            return
        span.set_attribute("reflection.insight_count", insight_count)
        span.set_attribute("reflection.plan_patch_generated", plan_patch_generated)
        span.set_attribute("reflection.elapsed_ms", elapsed_ms)
        tracer.end_span(span)

    def get_baggage_headers(self) -> dict[str, str]:
        if not self.baggage_propagation or not self._baggage:
            return {}
        return {f"otel-baggage-{k}": str(v)[:255] for k, v in self._baggage.items()}

    def cleanup(self) -> None:
        for span_list in (
            list(self._wave_spans.values()),
            list(self._node_spans.values()),
            list(self._replanner_spans.values()),
            list(self._reflection_spans.values()),
        ):
            for s in span_list:
                tracer.end_span(s)
        if self._supervisor_span:
            tracer.end_span(self._supervisor_span)
        if self._run_span:
            tracer.end_span(self._run_span)
        self._wave_spans.clear()
        self._node_spans.clear()
        self._replanner_spans.clear()
        self._reflection_spans.clear()
        self._supervisor_span = None
        self._run_span = None