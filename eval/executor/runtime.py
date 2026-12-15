"""Python evaluator runtime：与 Langfuse 平台 code evaluator 模板逐字段对齐。

平台 UI 给用户的模板中，用户代码形如::

    def evaluate(ctx: EvaluationContext) -> EvaluationResult:
        return EvaluationResult(scores=[Score(name="...", value=1.0, data_type="NUMERIC")])

executor 负责：
1. 提供这些 dataclass 类型（用户代码直接引用，无需自行定义）；
2. 把 worker 发来的 camelCase payload 映射为 snake_case ``EvaluationContext``；
3. 在沙箱 globals 中 exec 用户源码并调用 ``evaluate(ctx)``；
4. 把返回结果序列化为 wire 格式（``{scores:[...]}``，snake_case→camelCase）。
"""

from __future__ import annotations

import signal
from dataclasses import dataclass, field, is_dataclass
from typing import Any

# ── Runtime 类型（与平台模板严格一致，snake_case） ────────────────────────


@dataclass
class ToolCall:
    id: str = ""
    name: str = ""
    arguments: Any = None
    type: str = ""
    index: int = 0


@dataclass
class ObservationContext:
    input: Any = None
    output: Any = None
    metadata: Any = None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class ExperimentContext:
    item_expected_output: Any = None
    item_metadata: Any = None


@dataclass
class EvaluationContext:
    observation: ObservationContext
    experiment: ExperimentContext | None = None


@dataclass
class Score:
    value: int | float | str | bool
    name: str
    data_type: str | None = None
    comment: str | None = None
    config_id: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass
class EvaluationResult:
    scores: list[Score]


# ── 错误码（对齐 CodeEvalDispatcherErrorCode） ─────────────────────────────


class ExecutorError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _Timeout(Exception):
    pass


def _timeout_handler(signum: int, frame: Any) -> None:  # noqa: ARG001
    raise _Timeout("evaluator execution timed out")


# ── payload → ctx 映射（camelCase → snake_case） ──────────────────────────


def _coerce_tool_calls(raw: Any) -> list[ToolCall]:
    if not isinstance(raw, list):
        return []
    out: list[ToolCall] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        out.append(
            ToolCall(
                id=str(item.get("id", "")),
                name=str(item.get("name", "")),
                arguments=item.get("arguments"),
                type=str(item.get("type", "")),
                index=int(item.get("index", 0) or 0),
            )
        )
    return out


def build_ctx(payload: dict[str, Any]) -> EvaluationContext:
    obs = payload.get("observation") or {}
    observation = ObservationContext(
        input=obs.get("input"),
        output=obs.get("output"),
        metadata=obs.get("metadata"),
        tool_calls=_coerce_tool_calls(obs.get("toolCalls")),
    )
    experiment: ExperimentContext | None = None
    exp = payload.get("experiment")
    if isinstance(exp, dict):
        experiment = ExperimentContext(
            item_expected_output=exp.get("itemExpectedOutput"),
            item_metadata=exp.get("itemMetadata"),
        )
    return EvaluationContext(observation=observation, experiment=experiment)


# ── 用户代码执行 ───────────────────────────────────────────────────────────


def _runtime_globals() -> dict[str, Any]:
    return {
        "dataclass": dataclass,
        "field": field,
        "Any": Any,
        "ToolCall": ToolCall,
        "ObservationContext": ObservationContext,
        "ExperimentContext": ExperimentContext,
        "EvaluationContext": EvaluationContext,
        "Score": Score,
        "EvaluationResult": EvaluationResult,
    }


def run_user_code(source: str, ctx: EvaluationContext, timeout_s: int) -> EvaluationResult:
    """exec 用户源码并调用 ``evaluate(ctx)``，返回标准化 EvaluationResult。"""
    g = _runtime_globals()
    signal.signal(signal.SIGALRM, _timeout_handler)
    signal.alarm(timeout_s)
    try:
        try:
            exec(compile(source, "<code-evaluator>", "exec"), g)
        except _Timeout:
            raise ExecutorError("TIMEOUT", f"evaluator exceeded {timeout_s}s time limit")
        except Exception as e:  # noqa: BLE001 - 用户代码任意异常
            raise ExecutorError("USER_CODE_ERROR", f"{type(e).__name__}: {e}") from e
        fn = g.get("evaluate")
        if not callable(fn):
            raise ExecutorError("INVALID_SOURCE", "Evaluator source must define evaluate(ctx)")
        try:
            result = fn(ctx)
        except _Timeout:
            raise ExecutorError("TIMEOUT", f"evaluator exceeded {timeout_s}s time limit")
        except Exception as e:  # noqa: BLE001
            raise ExecutorError("USER_CODE_ERROR", f"{type(e).__name__}: {e}") from e
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
    return _normalize_result(result)


# ── 结果标准化 + wire 序列化 ───────────────────────────────────────────────


def _infer_data_type(value: Any) -> str:
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, (int, float)):
        return "NUMERIC"
    if isinstance(value, str):
        return "TEXT"
    return "NUMERIC"


def _score_to_wire(score: Any) -> dict[str, Any]:
    if isinstance(score, Score):
        data = {
            "name": score.name,
            "value": score.value,
            "dataType": score.data_type or _infer_data_type(score.value),
        }
        if score.comment is not None:
            data["comment"] = score.comment
        if score.config_id is not None:
            data["configId"] = score.config_id
        if score.metadata is not None:
            data["metadata"] = score.metadata
        return data
    if isinstance(score, dict):
        value = score.get("value")
        return {
            "name": score["name"],
            "value": value,
            "dataType": score.get("data_type") or score.get("dataType") or _infer_data_type(value),
            **({"comment": score["comment"]} if score.get("comment") is not None else {}),
            **({"configId": score["config_id"]} if score.get("config_id") is not None else {}),
            **({"metadata": score["metadata"]} if score.get("metadata") is not None else {}),
        }
    raise ExecutorError("INVALID_RESULT", f"unsupported score type: {type(score).__name__}")


def _normalize_result(result: Any) -> EvaluationResult:
    if result is None:
        return EvaluationResult(scores=[])
    if isinstance(result, EvaluationResult):
        return result
    if is_dataclass(result) and hasattr(result, "scores"):
        return EvaluationResult(scores=list(result.scores or []))
    if isinstance(result, dict):
        if "scores" in result:
            return EvaluationResult(scores=list(result["scores"] or []))
        return EvaluationResult(scores=[result])
    if isinstance(result, list):
        return EvaluationResult(scores=list(result))
    raise ExecutorError(
        "INVALID_RESULT",
        f"evaluate() must return EvaluationResult/dict/list, got {type(result).__name__}",
    )


def result_to_wire(result: EvaluationResult) -> dict[str, Any]:
    return {"scores": [_score_to_wire(s) for s in result.scores]}


__all__ = [
    "ToolCall",
    "ObservationContext",
    "ExperimentContext",
    "EvaluationContext",
    "Score",
    "EvaluationResult",
    "ExecutorError",
    "build_ctx",
    "run_user_code",
    "result_to_wire",
]