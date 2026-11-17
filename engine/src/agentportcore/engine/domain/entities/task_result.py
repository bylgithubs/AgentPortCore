from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TaskStatus(str, Enum):
    SUCCESS = "success"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass
class TaskResult:
    """统一的任务执行结果契约。

    替代原先 task_results 字典中的字符串值 + [ERROR]/[SKIPPED] 前缀协议。
    - status: 任务状态（success/error/skipped）
    - text: 任务输出文本（给 LLM/用户看的摘要）
    - error: 错误原因（status=error 时必填）
    - metadata: agent_slug、attempts、duration_ms 等元数据
    """

    status: TaskStatus
    text: str = ""
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status == TaskStatus.SUCCESS and self.error is not None:
            self.error = None
        if self.status == TaskStatus.ERROR and self.error is None:
            self.error = "unknown error"
        if self.status == TaskStatus.SKIPPED and not self.text:
            self.text = "skipped"

    @property
    def is_success(self) -> bool:
        return self.status == TaskStatus.SUCCESS

    @property
    def is_error(self) -> bool:
        return self.status == TaskStatus.ERROR

    @property
    def is_skipped(self) -> bool:
        return self.status == TaskStatus.SKIPPED

    def to_llm_text(self) -> str:
        if self.status == TaskStatus.SUCCESS:
            return self.text
        if self.status == TaskStatus.SKIPPED:
            return f"[skipped] {self.text}"
        return f"[error] {self.error}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "text": self.text,
            "error": self.error,
            "metadata": self.metadata,
        }


def task_ok(
    *,
    text: str = "",
    metadata: dict[str, Any] | None = None,
) -> TaskResult:
    return TaskResult(
        status=TaskStatus.SUCCESS,
        text=text,
        metadata=metadata or {},
    )


def task_error(
    *,
    error: str,
    text: str = "",
    metadata: dict[str, Any] | None = None,
) -> TaskResult:
    return TaskResult(
        status=TaskStatus.ERROR,
        error=error,
        text=text,
        metadata=metadata or {},
    )


def task_skipped(
    *,
    text: str = "skipped",
    metadata: dict[str, Any] | None = None,
) -> TaskResult:
    return TaskResult(
        status=TaskStatus.SKIPPED,
        text=text,
        metadata=metadata or {},
    )


def task_result_to_text(value: Any) -> str:
    """将 TaskResult 或旧格式字符串统一转为文本。"""
    if isinstance(value, TaskResult):
        return value.to_llm_text()
    return str(value) if value is not None else ""


def task_status_of(value: Any) -> TaskStatus:
    """获取任务状态，兼容旧格式字符串前缀（大小写不敏感）。"""
    if isinstance(value, TaskResult):
        return value.status
    if isinstance(value, str):
        lower = value.lower()
        if lower.startswith("[error]"):
            return TaskStatus.ERROR
        if lower.startswith("[skipped]"):
            return TaskStatus.SKIPPED
        return TaskStatus.SUCCESS
    return TaskStatus.SUCCESS