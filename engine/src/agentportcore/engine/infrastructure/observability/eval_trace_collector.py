"""OTel trace / metrics → 评测 adapter 维度原始数据的取数器。

为在线评测主路径（``evaluation.framework.OnlineEvalEngine``）提供 adapter 维度的 SUT 侧原始数据，
使 ``auditability`` / ``latency`` / ``token_cost`` 三个声明为 OTel 取数的维度
真正产出分数（对齐 docs/EVALUATION.md 的四层评测架构）。

设计约束：
- 单一事实来源：仅从 engine 进程内已有的 ``tracer`` / ``metrics`` /
  ``token_governor`` 取数，不新增外部组件、不重复采集。
- best-effort：任一取数源缺失或抛异常时该维度跳过（不产分），不阻断评测主路径。
- 依赖方向：本模块（engine 侧）对齐 evaluation 包 adapter 的输入契约
  （``metrics/adapters/base.py`` 文档化的 raw 口径），evaluation 包不反向依赖 engine。
- 口径保守：``auditability`` 只强制 run 根 span 必现（phase=run），不假设六层全有
  （L1 复杂度可能没有 replanner/reflection），避免对正常 run 误报；run 根 span
  来源有两条（RunTraceContext / 六层 builder），属性集不一致，故 run 层不参与
  optional 检查，仅 supervisor 及以下（仅由六层 builder 产生）检查 optional。
  必填/可选属性校验仅作用于 ``phase`` 属于六层契约的 span；trace 中混入的其他
  追踪 span（如 security_gate / embeddings / llm_gateway 等，无 phase 属性）不
  属于六层完备性契约，不计入缺失，否则每个真实 run 都会被误判为缺 phase。
- latency 优先取 trace 级 duration（trace span 的 min start / max end），不依赖
  主路径是否调用 ``metrics.end_run`` 回填；token_cost 优先取 ``metrics`` 中由
  ``record_token_usage(run_id=...)`` 回填的真实 LLM usage，``token_governor``
  粗估仅作无真实数据时的兜底。
"""

from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.stable.services.token_governor import token_governor
from agentportcore.engine.infrastructure.observability.metrics import metrics
from agentportcore.engine.infrastructure.observability.otel_tracer import (
    Phase28SixLayerSpanBuilder,
    tracer,
)
from agentportcore.engine.infrastructure.observability.slo_tracker import SLO_DEFINITIONS
from loguru import logger

# 六层契约 span 的合法 phase 集合。只有 phase 落在该集合内的 span 才参与
# 必填/可选属性校验；其余追踪 span（无 phase 或 phase 未知）不计入缺失。
SIX_LAYER_PHASES: frozenset[str] = frozenset(
    (
        Phase28SixLayerSpanBuilder.SPAN_LAYER_RUN,
        Phase28SixLayerSpanBuilder.SPAN_LAYER_SUPERVISOR,
        Phase28SixLayerSpanBuilder.SPAN_LAYER_WAVE,
        Phase28SixLayerSpanBuilder.SPAN_LAYER_NODE,
        Phase28SixLayerSpanBuilder.SPAN_LAYER_REPLANNER,
        Phase28SixLayerSpanBuilder.SPAN_LAYER_REFLECTION,
    )
)

# 关键 span 层（必现）：只要求 run 根 span。
CRITICAL_SPAN_LAYERS: tuple[str, ...] = (Phase28SixLayerSpanBuilder.SPAN_LAYER_RUN,)

# 六层契约 span 必填属性（Phase28 builder 每层 start_span 都会设置 phase）。
REQUIRED_ATTRS_ALL: tuple[str, ...] = ("phase",)

# 各层可选属性（用于 auditability B 级区分；缺则降级，不判失败）。
# 注意：run 层不在此列——run 根 span 可能来自 RunTraceContext（无六层元数据），
# 检查 optional 会把正常 run 误降为 B 级；run 层仅校验 critical/required。
OPTIONAL_ATTRS_BY_LAYER: dict[str, tuple[str, ...]] = {
    Phase28SixLayerSpanBuilder.SPAN_LAYER_SUPERVISOR: ("iteration", "decision", "replan_count"),
    Phase28SixLayerSpanBuilder.SPAN_LAYER_WAVE: ("wave_index", "node_count", "wave.completed"),
    Phase28SixLayerSpanBuilder.SPAN_LAYER_NODE: ("node_id", "agent_slug"),
    Phase28SixLayerSpanBuilder.SPAN_LAYER_REPLANNER: ("strategy",),
    Phase28SixLayerSpanBuilder.SPAN_LAYER_REFLECTION: ("reflection_type",),
}


def check_trace_completeness(spans: list[dict[str, Any]]) -> dict[str, int]:
    """校验 trace 完备性，对齐 ``TraceCompletenessAdapter`` 输入口径。

    返回 ``{"missing_critical_spans": int, "missing_required_attrs": int,
    "missing_optional_attrs": int}``。
    """
    seen_layers: set[str] = set()
    missing_required = 0
    missing_optional = 0
    for span in spans:
        attrs = span.get("attributes") or {}
        phase = attrs.get("phase")
        layer = phase if isinstance(phase, str) else None
        if layer is not None:
            seen_layers.add(layer)
        # 仅六层契约 span 参与必填/可选属性校验；无 phase / phase 未知的追踪 span
        # （security_gate / embeddings / llm_gateway 等）不计入缺失，避免误报。
        if layer not in SIX_LAYER_PHASES:
            continue
        for key in REQUIRED_ATTRS_ALL:
            if key not in attrs:
                missing_required += 1
        for key in OPTIONAL_ATTRS_BY_LAYER.get(layer, ()):
            if key not in attrs:
                missing_optional += 1
    missing_critical = sum(1 for layer in CRITICAL_SPAN_LAYERS if layer not in seen_layers)
    return {
        "missing_critical_spans": missing_critical,
        "missing_required_attrs": missing_required,
        "missing_optional_attrs": missing_optional,
    }


def _collect_auditability(spans: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not spans:
        return None
    return check_trace_completeness(spans)


def _run_complexity(spans: list[dict[str, Any]]) -> str:
    for span in spans:
        attrs = span.get("attributes") or {}
        if attrs.get("phase") == Phase28SixLayerSpanBuilder.SPAN_LAYER_RUN:
            level = attrs.get("complexity_level")
            if isinstance(level, str):
                return level.lower()
    return "l2"


def _trace_duration_ms(spans: list[dict[str, Any]]) -> float | None:
    """取 trace 级耗时：优先 run 根 span 自身 duration（已 end 时最准），
    兜底用全部 span 的 min start / max end 计算。无可用数据返回 None。"""
    for span in spans:
        attrs = span.get("attributes") or {}
        if attrs.get("phase") == Phase28SixLayerSpanBuilder.SPAN_LAYER_RUN and not span.get("parent_span_id"):
            duration = span.get("duration_ms")
            if duration and float(duration) > 0:
                return float(duration)
    starts = [s.get("start_time") for s in spans if s.get("start_time")]
    ends = [s.get("end_time") for s in spans if s.get("end_time")]
    if starts and ends:
        return (max(ends) - min(starts)) * 1000
    return None


def _collect_latency(run_id: str, spans: list[dict[str, Any]]) -> dict[str, Any] | None:
    duration_ms = _trace_duration_ms(spans)
    if not duration_ms or duration_ms <= 0:
        stats_duration = metrics.run_stats(run_id).get("duration_ms")
        if not stats_duration or float(stats_duration) <= 0:
            return None
        duration_ms = float(stats_duration)
    complexity = _run_complexity(spans)
    slo_name = f"{complexity}_p95_latency" if complexity in ("l1", "l2", "l3") else "l2_p95_latency"
    slo = SLO_DEFINITIONS.get(slo_name) or SLO_DEFINITIONS["l2_p95_latency"]
    threshold_ms = float(slo.target) * 1000.0
    return {"p95": float(duration_ms), "threshold_ms": threshold_ms}


def _collect_token_cost(run_id: str) -> dict[str, Any] | None:
    stats = metrics.run_stats(run_id)
    budget = token_governor.get_budget(run_id)
    budget_tokens = int(budget.total) if (budget and budget.total > 0) else int(token_governor.default_budget)

    tokens = stats.get("tokens") or {}
    used = int(tokens.get("input_tokens", 0) or 0) + int(tokens.get("output_tokens", 0) or 0)
    if used > 0:
        return {"tokens_used": used, "budget_tokens": budget_tokens}

    if budget is not None and budget.total > 0 and int(budget.used) > 0:
        return {"tokens_used": int(budget.used), "budget_tokens": int(budget.total)}
    return None


def build_adapter_raw(run_id: str) -> dict[str, dict[str, Any]]:
    """按 run_id 采集 adapter 维度原始数据（best-effort）。

    仅返回有可用数据源的维度；缺失维度不在结果中，由评分端跳过。
    """
    out: dict[str, dict[str, Any]] = {}
    try:
        spans = tracer.get_trace_spans(run_id)
    except Exception as exc:
        logger.debug(f"[eval_trace_collector] get_trace_spans failed run={run_id}: {exc}")
        spans = []

    raw = _collect_auditability(spans)
    if raw:
        out["auditability"] = raw

    try:
        raw = _collect_latency(run_id, spans)
    except Exception as exc:
        logger.debug(f"[eval_trace_collector] latency failed run={run_id}: {exc}")
        raw = None
    if raw:
        out["latency"] = raw

    try:
        raw = _collect_token_cost(run_id)
    except Exception as exc:
        logger.debug(f"[eval_trace_collector] token_cost failed run={run_id}: {exc}")
        raw = None
    if raw:
        out["token_cost"] = raw

    return out


__all__ = [
    "CRITICAL_SPAN_LAYERS",
    "OPTIONAL_ATTRS_BY_LAYER",
    "REQUIRED_ATTRS_ALL",
    "SIX_LAYER_PHASES",
    "build_adapter_raw",
    "check_trace_completeness",
]