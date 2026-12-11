"""OpenTelemetry + Langfuse 可观测性集成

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
- Langfuse：LangChain/LangGraph 细粒度 run 追踪，官方 CallbackHandler 通过
  var_child_runnable_config 在 run 上下文内全局挂载，以 trace_id=run_id 关联 engine run trace
"""

from __future__ import annotations

import contextvars
import os
import time
from dataclasses import dataclass
from typing import Any

from loguru import logger

from agentportcore.shared.observability import run_id_to_trace_id_hex

_current_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)
_current_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("span_id", default=None)

_current_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_run_id", default=None)

_current_otel_span: contextvars.ContextVar[Any] = contextvars.ContextVar("current_otel_span", default=None)

MAX_IN_MEMORY_TRACES = 2000


def _normalize_otlp_endpoint(default: str = "http://localhost:4317") -> tuple[str, bool]:
    """统一读取并规范化 OTLP endpoint，返回 (host:port, insecure)。

    生产 setup 路径与 dev/console fallback 路径共用，消除两套 endpoint 解析与
    insecure 策略漂移（grpc exporter 期望 host:port，scheme 需剥离）。
    """
    raw = (
        os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or default
    )
    endpoint = raw.replace("http://", "").replace("https://", "")
    insecure = os.environ.get("OTEL_EXPORTER_OTLP_INSECURE", "true").lower() in ("1", "true", "yes")
    return endpoint, insecure


def _build_otel_resource():
    """构造统一 OTel Resource，保证所有导出模式下 span 都带 service.name。"""
    from opentelemetry.sdk.resources import Resource

    return Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "agentportcore")})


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
    """可观测性 Tracer（支持原生 OTel + Langfuse + SimpleTracer fallback）"""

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

        provider = TracerProvider(resource=_build_otel_resource())

        if exporter == "console":
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        elif exporter in ("jaeger", "otlp"):
            try:
                from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

                endpoint, insecure = _normalize_otlp_endpoint()
                otlp_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=insecure)
                provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
                logger.info(f"OTLP trace exporter initialized: endpoint={endpoint}, insecure={insecure}")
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
        self._evict_old_traces()

        span._otel_span, span._otel_token = self._start_otel_span(
            name, trace_id=span.trace_id, attributes=attributes
        )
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
        self._end_otel_span(span, reset_context=True)

    def end_span_safe(self, span: SimpleSpan) -> None:
        """Context-unsafe end — 跳过 ContextVar reset (用于跨 context 回调)."""
        span.end()
        self._span_stack = [s for s in self._span_stack if s is not span]
        self._end_otel_span(span, reset_context=False)

    def get_current_trace_id(self) -> str | None:
        return _current_trace_id.get()

    def get_trace_spans(self, trace_id: str) -> list[dict[str, Any]]:
        spans = self._spans.get(trace_id, [])
        return [s.to_dict() for s in spans]

    def list_trace_summaries(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        summaries: list[dict[str, Any]] = []
        for trace_id, spans in self._spans.items():
            if not spans:
                continue
            starts = [s.start_time for s in spans]
            ends = [s.end_time for s in spans if s.end_time is not None]
            root = next((s for s in spans if s.parent_span_id is None), spans[0])
            summary = {
                "trace_id": trace_id,
                "root_span_name": root.name,
                "span_count": len(spans),
                "start_time": min(starts) if starts else None,
                "end_time": max(ends) if ends else None,
                "duration_ms": (max(ends) - min(starts)) * 1000 if starts and ends else None,
                "has_error": any(s.status == "ERROR" for s in spans),
            }
            summaries.append(summary)
        summaries.sort(key=lambda s: s.get("start_time") or 0.0, reverse=True)
        total = len(summaries)
        page = summaries[offset : offset + limit]
        return {"total": total, "offset": offset, "limit": limit, "traces": page}

    def get_mode(self) -> str:
        return self._mode

    def mark_enabled(self, mode: str) -> None:
        self._mode = mode
        self._enabled = True

    def _otel_active(self) -> bool:
        return self._mode in ("otlp", "jaeger", "console")

    @staticmethod
    def _sanitize_otel_attributes(attributes: dict[str, Any] | None) -> dict[str, Any]:
        if not attributes:
            return {}
        safe: dict[str, Any] = {}
        for k, v in attributes.items():
            if v is None or isinstance(v, (str, bool, int, float)):
                safe[k] = v
            elif isinstance(v, (list, tuple)):
                safe[k] = [str(x) for x in v][:50]
            else:
                safe[k] = str(v)[:1000]
        return safe

    def _start_otel_span(
        self, name: str, *, trace_id: str | None, attributes: dict[str, Any] | None
    ) -> tuple[Any, Any]:
        if not self._otel_active():
            return None, None
        try:
            from opentelemetry import trace as otrace
            from opentelemetry.trace import SpanContext, TraceFlags

            ot = otrace.get_tracer("agentportcore")
            attrs = self._sanitize_otel_attributes(attributes)
            parent = _current_otel_span.get()
            if parent is not None:
                ctx = otrace.set_span_in_context(parent)
                os_ = ot.start_span(name, context=ctx, attributes=attrs or None)
            elif trace_id:
                tid_hex = run_id_to_trace_id_hex(trace_id)
                root_sc = SpanContext(
                    trace_id=int(tid_hex, 16),
                    span_id=int.from_bytes(os.urandom(8), "big"),
                    is_remote=False,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )
                ctx = otrace.set_span_in_context(otrace.NonRecordingSpan(root_sc))
                os_ = ot.start_span(name, context=ctx, attributes=attrs or None)
            else:
                os_ = ot.start_span(name, attributes=attrs or None)
            token = _current_otel_span.set(os_)
            return os_, token
        except Exception:
            logger.exception("OTel span create failed; falling back to in-memory only")
            return None, None

    def _end_otel_span(self, span: SimpleSpan, *, reset_context: bool) -> None:
        os_ = getattr(span, "_otel_span", None)
        if os_ is None:
            return
        try:
            from opentelemetry.trace import Status, StatusCode

            if span.status == "ERROR":
                os_.set_status(Status(StatusCode.ERROR, str(span.attributes.get("error.message", ""))))
            for k, v in span.attributes.items():
                try:
                    os_.set_attribute(k, self._sanitize_otel_attributes({k: v})[k])
                except Exception:
                    pass
            os_.end()
        except Exception:
            pass
        if reset_context:
            token = getattr(span, "_otel_token", None)
            if token is not None:
                try:
                    _current_otel_span.reset(token)
                except Exception:
                    pass

    def _evict_old_traces(self) -> None:
        while len(self._spans) > MAX_IN_MEMORY_TRACES:
            oldest = next(iter(self._spans))
            self._spans.pop(oldest, None)

    def flush(self) -> None:
        try:
            from opentelemetry import trace as otrace

            provider = otrace.get_tracer_provider()
            if hasattr(provider, "force_flush"):
                provider.force_flush()
        except Exception:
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
        attrs = {
            "phase": Phase28SixLayerSpanBuilder.SPAN_LAYER_RUN,
            "run_id": self.run_id,
            "agent_slug": self.agent_slug or "unknown",
            **self.attributes,
        }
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


@dataclass
class _LangfuseRunToken:
    """复合清理句柄：LangChain child config token + propagate_attributes 上下文。"""

    var_token: contextvars.Token | None = None
    propagate_cm: Any | None = None


def enter_langfuse_run_trace(
    run_id: str,
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
    trace_name: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> _LangfuseRunToken | None:
    """在 run 上下文内挂载 per-run Langfuse LangChain CallbackHandler，并传播 trace 级属性。

    利用 LangChain 官方 ``var_child_runnable_config`` contextvar，使当前 run 内
    所有 LangChain/LangGraph 调用自动携带该 handler，细粒度 run 写入 Langfuse，
    并以 ``trace_id=run_id_to_trace_id_hex(run_id)`` 关联到 engine 的 run trace（与 emit_run_trace/emit_run_score 对齐）。

    同时进入 ``propagate_attributes`` 上下文（Langfuse SDK v5 官方方式），使 handler
    产生的所有 observation 继承 user_id / session_id / tags / trace_name，接通
    Langfuse UI 的 Sessions / Users / Topics 栏目。必须在任何 LangChain 调用前调用，
    官方文档明确仅当前活动 span 及之后创建的 span 才会获得属性。

    未配置 Langfuse 密钥或 handler 构造失败时降级（返回 None），绝不阻断主执行流程。
    配套 :func:`reset_langfuse_run_trace` 在 run 结束时还原 contextvar 与属性上下文。
    """
    try:
        from agentportcore.evaluation.langfuse_client import langfuse_configured, run_attributes_context

        if not langfuse_configured():
            return None
        from langchain_core.runnables.config import var_child_runnable_config
        from langfuse.langchain import CallbackHandler

        prop_cm = run_attributes_context(
            run_id=run_id,
            user_id=user_id,
            session_id=session_id,
            tags=tags,
            trace_name=trace_name,
            metadata=metadata,
        )
        prop_cm.__enter__()
        try:
            handler = CallbackHandler(trace_context={"trace_id": run_id_to_trace_id_hex(run_id)})
            var_token = var_child_runnable_config.set({"callbacks": [handler]})
            return _LangfuseRunToken(var_token=var_token, propagate_cm=prop_cm)
        except Exception:
            prop_cm.__exit__(None, None, None)
            raise
    except Exception as exc:
        logger.debug(f"langfuse run trace attach skipped (run={run_id}): {exc}")
        return None


def reset_langfuse_run_trace(token: _LangfuseRunToken | None) -> None:
    """还原 :func:`enter_langfuse_run_trace` 设置的 LangChain child config 与属性传播上下文。"""
    if token is None:
        return
    try:
        from langchain_core.runnables.config import var_child_runnable_config

        if token.var_token is not None:
            var_child_runnable_config.reset(token.var_token)
    except Exception as exc:
        logger.debug(f"langfuse run trace var reset failed: {exc}")
    try:
        if token.propagate_cm is not None:
            token.propagate_cm.__exit__(None, None, None)
    except Exception as exc:
        logger.debug(f"langfuse run trace propagate reset failed: {exc}")


class OpenTelemetrySetup:
    """OTel 全链路初始化

    生产部署统一入口：一次 setup() 完成 TracerProvider + FastAPI/SQLAlchemy 自动埋点。
    """

    @staticmethod
    def setup(app: Any | None = None) -> bool:
        try:
            from opentelemetry import trace
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
        except ImportError:
            return False

        try:
            endpoint, insecure = _normalize_otlp_endpoint("otel-collector:4317")
            provider = TracerProvider(resource=_build_otel_resource())
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=insecure)))
            trace.set_tracer_provider(provider)

            try:
                from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

                if app is not None:
                    FastAPIInstrumentor.instrument_app(app)
            except ImportError:
                pass

            try:
                from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

                SQLAlchemyInstrumentor().instrument()
            except ImportError:
                pass

            logger.info(f"OTel full-chain initialized: endpoint={endpoint}, insecure={insecure}")
            return True
        except Exception as exc:
            logger.warning(f"OTel setup failed: {exc}")
            return False


def setup_langfuse(
    *, public_key: str | None = None, secret_key: str | None = None, base_url: str = "http://localhost:3001"
) -> bool:
    """启用 Langfuse 集成（LLM 可观测后端）

    提供 Trace UI / Eval / Datasets / Experiments 能力，并通过
    :func:`enter_langfuse_run_trace` 覆盖 LangChain/LangGraph 细粒度 run 追踪。
    未配置密钥时为 no-op，不影响主流程。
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
    import uuid

    raw = trace_id or uuid.uuid4().hex
    tid = run_id_to_trace_id_hex(raw)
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
    """Phase 28: 全链路 Span 构建器.

    与 OTelTracer 协同工作:
      - OTelTracer 负责底层 SimpleSpan 创建/结束/trace context 管理
      - 本类负责契约层 Span 的标准化命名与属性

    契约层常量 (SPAN_LAYER_*) 供 eval_trace_collector 识别 trace 中属于
    六层完备性契约的 span (run/supervisor/wave/node/replanner/reflection);
    当前仅 Node 层在生产中实际发射 (受 enable_otel_full_chain_trace 开关控制),
    Run 根 span 由常驻的 RunTraceContext 发射并以 run_id 作为 trace_id,
    其余层为契约预留、暂未接通埋点.
    """

    SPAN_LAYER_RUN = "run"
    SPAN_LAYER_SUPERVISOR = "supervisor"
    SPAN_LAYER_WAVE = "wave"
    SPAN_LAYER_NODE = "node"
    SPAN_LAYER_REPLANNER = "replanner"
    SPAN_LAYER_REFLECTION = "reflection"

    def __init__(
        self,
        *,
        enabled: bool = True,
        active_layers: set[str] | None = None,
    ) -> None:
        self.enabled = enabled
        self.active_layers = active_layers or {self.SPAN_LAYER_NODE}
        self._node_spans: dict[str, SimpleSpan] = {}

    def _should_create(self, layer: str) -> bool:
        return self.enabled and layer in self.active_layers

    def start_node_span(
        self,
        node_id: str,
        *,
        run_id: str | None = None,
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
        if run_id:
            attrs["run_id"] = run_id
        if attributes:
            attrs.update(attributes)
        span = tracer.start_span(f"phase28.node.{node_id}", trace_id=run_id, attributes=attrs)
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