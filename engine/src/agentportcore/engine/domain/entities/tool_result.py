from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

TOOL_RESULT_TEXT_MAX_CHARS = 2000
TOOL_RESULT_TEXT_MAX_TOKENS = 500


@dataclass
class ToolResult:
    """统一的工具输出契约。

    所有工具（内置工具、MCP 工具、记忆工具等）都应返回 ToolResult。
    - success: 调用是否成功
    - data: 结构化数据（JSON-serializable），供持久化/审计使用
    - text: 给 LLM 看的摘要，长度受限（≤2000 字符 ≈ 500 tokens）
    - error: 失败原因（success=False 时必填）
    - tokens_used: 本次调用消耗的 token（如可估算）
    - metadata: 来源、耗时等元数据
    """

    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    text: str = ""
    error: str | None = None
    tokens_used: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.success and self.error is not None:
            self.error = None
        if not self.success and self.error is None:
            self.error = "unknown error"
        if len(self.text) > TOOL_RESULT_TEXT_MAX_CHARS:
            self.text = self.text[:TOOL_RESULT_TEXT_MAX_CHARS]

    def to_llm_text(self) -> str:
        """返回给 LLM 的文本表示。"""
        if self.success:
            return self.text or json.dumps(self.data, ensure_ascii=False, default=str)
        if self.text:
            return self.text
        return f"[tool error] {self.error}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "data": self.data,
            "text": self.text,
            "error": self.error,
            "tokens_used": self.tokens_used,
            "metadata": self.metadata,
        }

    def __str__(self) -> str:
        return self.to_llm_text()


def ok(
    *,
    text: str = "",
    data: dict[str, Any] | None = None,
    tokens_used: int = 0,
    metadata: dict[str, Any] | None = None,
) -> ToolResult:
    return ToolResult(
        success=True,
        text=text,
        data=data or {},
        tokens_used=tokens_used,
        metadata=metadata or {},
    )


def fail(
    *,
    error: str,
    text: str = "",
    data: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> ToolResult:
    return ToolResult(
        success=False,
        error=error,
        text=text or f"[error] {error}",
        data=data or {},
        metadata=metadata or {},
    )


def coerce_to_tool_result(raw: Any) -> ToolResult:
    """将任意工具返回值标准化为 ToolResult。

    兼容旧格式：str / dict / ToolResult / 其他。
    """
    if isinstance(raw, ToolResult):
        return raw
    if isinstance(raw, str):
        return ok(text=raw)
    if isinstance(raw, dict):
        success = raw.get("success", True)
        if success is False:
            return fail(
                error=str(raw.get("error") or "tool failed"),
                text=str(raw.get("text") or raw.get("message") or ""),
                data={k: v for k, v in raw.items() if k not in ("success", "error", "text", "message")},
            )
        return ok(
            text=str(raw.get("text") or raw.get("message") or ""),
            data={k: v for k, v in raw.items() if k not in ("success", "text", "message")},
        )
    try:
        serialized = json.dumps(raw, ensure_ascii=False, default=str)
        return ok(text=serialized)
    except Exception:
        return ok(text=str(raw))


def coerce_to_llm_text(raw: Any) -> str:
    """将工具返回值转换为给 LLM 的纯文本（LangChain 工具调用约定）。"""
    result = coerce_to_tool_result(raw)
    return result.to_llm_text()


def validate_tool_input(tool_name: str, args: dict[str, Any], input_schema: dict[str, Any] | None) -> tuple[bool, str]:
    """校验工具输入参数是否符合 input_schema。

    返回 (is_valid, error_message)。
    宽松模式：schema 为空或校验失败时仅告警，不硬拒绝。
    """
    if not input_schema:
        return True, ""
    properties = input_schema.get("properties") or {}
    required = input_schema.get("required") or []

    for field_name in required:
        if field_name not in args or args[field_name] is None:
            return False, f"missing required field: {field_name}"

    for field_name, value in args.items():
        if field_name not in properties:
            continue
        prop = properties[field_name]
        expected_type = prop.get("type")
        if expected_type and not _check_type(value, expected_type):
            logger.warning(
                f"[tool_input_validation] {tool_name}.{field_name} expected {expected_type}, got {type(value).__name__}"
            )
            return False, f"field {field_name} expected {expected_type}, got {type(value).__name__}"

    return True, ""


def _check_type(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def estimate_tokens(text: str) -> int:
    """粗估 token 数：中文 1 字 ≈ 1.5 token，英文 4 字符 ≈ 1 token。"""
    if not text:
        return 0
    char_count = len(text)
    cjk_count = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    ascii_count = char_count - cjk_count
    return int(cjk_count * 1.5 + ascii_count / 4)
